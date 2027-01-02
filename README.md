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

The following operating systems are supported:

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
-	Asks for the networks to run, their RPC URLs and the IPFS settings, and writes them to `config`
-	Asks for the node wallet's private key where `config` holds none of 64 characters, or generates one with the `ethkey` tool
-	Installs ansible where the system has none, and runs the ansible playbook
-	Ends where the wallet holds the minimum gas on none of the networks the playbook checks (`roles/validate_config_file/vars/main.yml`)
-	Installs the kernel `linux-generic-hwe-20.04` on Ubuntu 20.04 and 22.04 where the running kernel is older than 5.13
-	Restarts the system where the new kernel needs it; the installer is then run again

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

## Manual Installation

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


### 4. Create the config file

`PRIVATE_KEY` is the private key of the node's own wallet, `NETWORK` the networks it runs (section "Networks and platforms").

```bash
$ cd mvp-pox-node
$ cat << EOF > config
PRIVATE_KEY=<64 hex digits>
NETWORK="bloxberg_testnet_pox20"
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
    "msg": "Ethernity NODE installation finished"
}
```

### 6. Check if the service is running correctly.

Service status can be seen by running the below command.

```
systemctl status etny-vagrant.service
```

## Upgrading

The commands below take the release of `master`, the agent's 3.8 line, which serves PoX 1.0; this line (4.x, PoX 2.0 alone) has no upgrade of its own. To upgrade a node of the 3.8 line to its latest version, please use the automated installer by running the following commands:
```
$ cd && cd mvp-pox-node
$ git fetch origin
$ git reset --hard origin/master
$ ./etny-node-installer.sh
```

`git reset --hard` puts the files of the release in place; `config` and `Vagrantfile`, which hold the node's own settings, are no files of the release and stay as they are. A file of the release that was changed on the host is put back. The agent in the VM takes the release when its service next starts: `sudo systemctl restart etny-vagrant`.

### Another branch on a test machine

At every start of the agent's service the start script updates the VM's checkout of the agent (`/home/vagrant/etny/node/etny-repo`): `git fetch origin`, `git reset --hard origin/master`, `git pull`. Two settings of that checkout make the update take another branch of the repository, `<branch>`, in place of `master`, `<current>` being the branch the checkout stands on (`git symbolic-ref --short HEAD`, `master` on an installed node):
```
$ cd /home/vagrant/etny/node/etny-repo
$ git config remote.origin.fetch '+refs/heads/<branch>:refs/remotes/origin/master'
$ git config branch.<current>.merge refs/heads/<branch>
$ sudo systemctl restart etny-node
```
The fetch then writes `<branch>` as `origin/master`, the reset puts its head in place and the pull merges it, at every start while the branch moves. The way back to `master` is the two settings as a clone writes them:
```
$ git config remote.origin.fetch '+refs/heads/*:refs/remotes/origin/*'
$ git config branch.<current>.merge refs/heads/master
$ sudo systemctl restart etny-node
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
`polygon_amoy_unsafe_pox20`, no choice of the menu, has the section
`[POLYGON_AMOY_UNSAFE_POX20]`. The agent reads every section (`node/config.py`
`load_table`) as the network its `shortname` names; any other key is the
value of the setting `<NETWORK>_<KEY>` of that network. A section holds:

- the network's release facts, which the table alone sets: `CHAIN_ID`,
  `BLOCK_TIME` (seconds), `CONTRACT_ADDRESS` (the PoX;
  `bloxberg_testnet_pox20` names the one deployed on the bloxberg testnet,
  every other network of this table none),
  `IMAGE_REGISTRY_CONTRACT_ADDRESS`, `GAS_PRICE_MEASURE` (the unit of the
  gas settings), `EIP1559`, `MIDDLEWARE`, `INTEGRATION_TEST_IMAGES` (the
  trustedzones the node tests), `TRUSTEDZONE_IMAGES` (the network's
  trustedzones, a name followed by `:sgx` for one that runs without a CAS)
  and `BLOCK_NUMBERS` (whose blocks the network's contracts count: `own`, the
  chain's own, on the Amoy and bloxberg pairs, `parent`, its parent
  chain's, on the LiteForge pair), and where the
  network has them `ESR_CONTRACT_ADDRESS` (the Enclave State Registry),
  `CAS_SESSION_REGISTRY_ADDRESS`, `VALIDATOR_REGISTRY_ADDRESS` and
  `IPFS_ENDPOINTS_ADDRESS` (the ethernity-cas contracts);
- the release facts of PoX 2.0 matching where the network's value is not
  the agent's (`node/config.py` `NetworkConfig`): `BEAT_GAS_ALLOWANCE`, the
  gas a heartbeat is given above its estimate while late claims are pending
  (690000 on the bloxberg testnet pair; the code's 1200000 elsewhere),
  `MATCHING_PAGE_ENTRIES`, the roll entries of one page of a roll's read
  (650 on the bloxberg testnet pair, 1450 on the LiteForge pair; the code's
  800 elsewhere), read and used by nothing on this line, and
  `PROBE_IMAGE`, the registry name of the memory
  probe of each enclave size with `{size}` for the size in GiB
  (`ecld-probe-{size}g` on the networks of trustedzones provisioned by a
  CAS; the `-unsafe` twins take the code's empty name, under which no probe
  runs);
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
variables alone, never their values. Of a network's `RPC_URL` the log shows
the scheme and the host alone: in every line, the text of a failed request
among them, the URL, its path and its query stand as
`<scheme>://<host>`.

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
| `MINIMUM_GAS_AT_START`: below it the node takes no order on the network; its heartbeats and a running order go on | the table |
| `GAS_PRICE`, `MAX_FEE_PER_GAS`, `MAX_PRIORITY_FEE_PER_GAS`: in `GAS_PRICE_MEASURE` | the table |
| `LOGS_CHUNK_BLOCKS`: the blocks one `eth_getLogs` call reads | the table where it sets one, else 9000 |
| `DO_REQUEST_MAX_AGE_SECONDS`: the age past which a DO request takes no order | `DO_REQUEST_MAX_AGE_SECONDS` (86400) |
| `TIP_PER_CU_HOUR_WEI`, `ACCEPT_RESERVED`, `FARM_INVITE`, `FARM_ACCEPT`, `APPOINT_ACCEPT` | the code: 0, false, empty, false, empty |
| `POST_BOND`: whether the node posts the bond its offer needs; false: none, and while the bond lacks the node serves nothing on the network | the code: true |
| `PAYOUT_ADDRESS`: the node's rewards wallet, an address with its EIP-55 checksum, which the node names on the PoX once and its own key changes no more (section "PoX 2.0 matching"); empty names none, and the node itself is paid | the code: empty |
| `WITHDRAW_ABOVE_WEI`: the token weis of the ledger balance of the node's payout address on the PoX above which the running agent withdraws that balance (section "PoX 2.0 matching"); 0 withdraws nothing | the code: 0 |
| `CLAIM_AHEAD_BLOCKS`: the blocks before its step a mandated node claims | the table where it sets one (2 on the bloxberg testnet pair), else 0 |
| `CLAIM_SPREAD_NODES`, `CLAIM_STAND_LIMIT`: the spread and the stand limit of a node that is not mandated | the code: 8, 2 |
| `CLAIM_HOLD_BACK`, `CLAIM_MARKED_IMAGES` | the code: false, false |
| `TIP_KEEP_PERCENT`, `FEE_CEILING_PAUSE_PERCENT`, `MINIMUM_SCORE_HOLD` | the code: 10, 80, true |
| `MATCHING_LAG_BLOCKS`: the replica lag of the network's RPC, in blocks | the code: 1 |
| `ENCLAVE_MEMORY_GIB`, `EPC_MIB`: the enclave memory and the EPC the offer states at most; 0 for the bench record's | the code: 0, 0 |

The settings of PoX 2.0 matching, from `PAYOUT_ADDRESS` on, take any text as
their argument: a value that is not of the setting's type (a whole number,
or a boolean as `true` or `false`), or a number below 0, is read as the
setting's default with one warning that names its variable, and the start
goes on; a `PAYOUT_ADDRESS` that is no address with its EIP-55 checksum (a
digit wrong, the letters of one case), or is the zero address or the PoX's
own, names no wallet and is said at ERROR by its variable and the rule,
without the value. This line sends no claim; its offer
states the tip `TIP_PER_CU_HOUR_WEI` and the gas of the node's placement
(`node/gas_profile.py`, the average of its placements' receipts, seeded at
246,589 on the bloxberg testnet pair) at the reader's average gas price and
token rate, spread over one CU-hour of the offer and rounded up; while the
tip it computes is more than `TIP_KEEP_PERCENT` percent from the tip of its
AVAILABLE offer it sends `setOfferTip`, at most once a slot, and announces
again. With `ACCEPT_RESERVED` true, on a network whose PoX names a
reservation broker, the offer is added accepting reserved orders (an
offer of the other flag is cancelled, added and announced again, a BOOKED
one after its order; none is added while a reason to take no order stands,
section "PoX 2.0 matching"), the node keeps its commitment to them on the broker
(`commitReserved` for twice the broker's `commitMinSeconds`, made again
when less than one of it is left; nothing while its `recommitAfter` is
ahead, and nothing again after a refusal of the broker, said once, until
the commitment or `commitMinSeconds` changes), and it runs the reserved
orders the broker places on its offer (section "The placement"); false,
or where the PoX names no broker, the offer accepts none and no commitment
is sent. `FARM_ACCEPT` true, beside `ACCEPT_RESERVED` true on a network
whose PoX names a broker, accepts the hand-overs of reserved orders the
broker's `HandoverRequested` logs announce to the node's farm, and those
that appoint the node announced by a node `APPOINT_ACCEPT` names (section
"PoX 2.0 matching"); true without them it is said once and nothing is read.
`APPOINT_ACCEPT` holds the announcing nodes' addresses, each 0x and 40 hex
digits, separated by commas; a value with an entry of another form names no
node and is said once at ERROR, without the value; one that names nodes
beside `FARM_ACCEPT` false is said once. `CLAIM_AHEAD_BLOCKS`,
`CLAIM_SPREAD_NODES`, `CLAIM_STAND_LIMIT`, `CLAIM_HOLD_BACK`,
`CLAIM_MARKED_IMAGES` and `MATCHING_LAG_BLOCKS` are read and used by
nothing.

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
| `ENCLAVE_IMAGE_TREES_KEPT`: the image trees whose images docker keeps; a value that is no whole number of at least 1 is read as 5, with one warning | none | 5 |
| `COMPOSE_API_VERSION`: handed to docker-compose where it is `auto` or a version number | none | unset |
| `OFFER_MEMORY_RESERVE_GIB`, `OFFER_STORAGE_RESERVE_GIB`: the memory and the storage an offer on a network with PoX 2.0 matching keeps back, in GiB; a value that is no whole number of at least 0 is read as the default, with one warning | none | 1, 20 |
| `MEMBERS_PRIVATE_ADDRESSES`: `True` lets the agent ask the validators' members, for the record request and the read of a CAS's identity, at addresses that are not public (loopback, private, link-local, carrier-grade NAT), for a network whose members stand on the node's own private net. Of the addresses a validator publishes, one that is not of their form, or no UTF-8 text, is passed over and the others are asked | none | False |

The mirror's settings (`REPLICATION_ONLY`, `IPFS_INTAKE_BIND` and the payload
intake's other `IPFS_INTAKE_*`) and the
replication's (`ESR_REPLICATION_INTERVAL_SECONDS`, `ESR_MIN_FREE_STORAGE_GB`,
`IMAGE_REGISTRY_SCAN_BLOCKS`, `REGISTERED_*`) are variables of the
environment alone, named in section "Mirror mode". The agent's own arguments
are `-k`/`--privatekey`, `-n`/`--network`, `-b`/`--bandwidth` (1: the
bandwidth in Mbit/s the node's record and its offer state) and
`-e`/`--endpoint` (the object store's address, `localhost:9000`). The object
store's login is no setting: the agent draws it itself (section "The object
store").
`-u`/`--access_key` and `-p`/`--secret_key` are options the agent does not
define: an agent started with them goes on without them, and the warning
`Ignored unrecognized arguments: ...` names `--access_key` and
`--secret_key` alone, neither short form and no value.

The agent's version is `VERSION` in `node/version.py`. The agent reads no
`.env` file.

## Networks and platforms

This 4.x line of the agent runs PoX 2.0 alone; the 3.8 line runs PoX 1.0. `-n`/`--network` names the networks the agent runs (`node/config.py`), each named with `_pox20`: `polygon_amoy_pox20`, `bloxberg_testnet_pox20` and `litvm_liteforge_pox20`, and their `-unsafe` twins `polygon_amoy_unsafe_pox20`, `bloxberg_testnet_unsafe_pox20` and `litvm_liteforge_unsafe_pox20`. Without `-n`, or with `pox20`, `auto`, `all` or `testnet`, the agent loads every network of the table, each twin joined with its network unless the twin names no PoX and its network names one. A list of network names loads exactly the networks it names, in any letter case, a name at each place it is given; a twin named beside its network joins it on the same terms. A word that names no network of the table is passed over with one line (`<word> is no network of this agent, which runs the PoX 2.0 networks (...); the 3.8 line of the agent runs the PoX 1.0 networks. <word> is passed over`), and with no network left the agent ends with code 0 (`No network of this agent is named; the agent ends`).

| Network | Name |
|---|---|
| Polygon Amoy | `polygon_amoy_pox20`, `polygon_amoy_unsafe_pox20` |
| bloxberg testnet | `bloxberg_testnet_pox20`, `bloxberg_testnet_unsafe_pox20` |
| LitVM LiteForge | `litvm_liteforge_pox20`, `litvm_liteforge_unsafe_pox20` |

`bloxberg_testnet_pox20` names the PoX deployed on the bloxberg testnet with its image registry, SessionRegistry, ValidatorRegistry, IPFS endpoints contract and Enclave State Registry; its twin and every other network of the table name none (`CONTRACT_ADDRESS` is empty): at its start a handle of such a network logs that the PoX is not named, sends nothing on the network and reads its table again every 10 minutes, while the other networks go on (section "The 2.0 PoX"). A twin that names no PoX beside its network that names one is not joined to it: it is loaded under its own name.

A network's settings and files are kept under its name: `<NAME>_<SETTING>` in the operator's `config` and the service's environment, the argument `--<name>_<setting>`, its section of `networks.ini` and the directory `node/<name>/`. The state the agent keeps in that directory belongs to the PoX its `contract.txt` names: where that names another PoX than the network's, the agent removes, at a handle's construction and before it reads any of them, `esr_progress.json`, `capability.json`, `bench.json`, `gas_profile.json`, `farm.json`, `record.json`, `standing.json`, `placement.json`, `verdicts.json`, `acceptance.json`, `keeper.json`, `own_handover.json`, `certified_builds.json`, the tested LAS files and the folder `orders/` with all it holds (`CacheConfig.pox_state_paths`), and `contract.txt` then names the network's PoX; the pin cache (`ipfs_cache.txt`), the files and trees it names, the spool of pending pins and the records of the enclave images stay. A directory without `contract.txt` keeps its state and takes one. The payload intake takes a network's requests under the runners' name of the network, its name without `_pox20` (`/payload/polygon_amoy/`). The installer's list (`networks.ini`) writes the names into the `NETWORK` line of the node's `config`.

A testnet comes in two kinds. `polygon_amoy_pox20`, `bloxberg_testnet_pox20` and `litvm_liteforge_pox20` run trustedzones provisioned by a CAS (`ecld-pynithy-amoy-pox20`, `ecld-nodenithy-amoy-pox20`; `etny-pynithy-testnet-pox20`, `etny-nodenithy-testnet-pox20`; `ecld-pynithy-litvm-testnet-pox20`, `ecld-nodenithy-litvm-testnet-pox20`), which need a platform that produces a DCAP quote (requirement `dcap`, the default for a name in `<NETWORK>_TRUSTEDZONE_IMAGES`). Their `-unsafe` twins have the chain of the network they are named after and run only that network's `-unsafe` trustedzones (each name above with `-unsafe`), which are debug-signed, self-sign their certificate from their measurement and contact no CAS: any platform with hardware SGX runs them (requirement `sgx`, written `name:sgx`), EPID-only and SGX1 with or without FLC included. Loaded together with the network it is named after, an `-unsafe` network joins it as one handle on their shared contract, from the same wallet, on the same chain and RPC, under that network's settings, `MINIMUM_GAS_AT_START` and `PAYOUT_ADDRESS` among them: of the twin's own its lists of images alone count; a twin whose chain or protocol contract is not its network's stops the start with an error, but for a twin that names no protocol contract beside a network that names one, which is loaded alone.

The agent runs a trustedzone only after an integration test has passed on this platform: the trustedzone's own (`<NETWORK>_INTEGRATION_TEST_IMAGES`), or one that covers its requirement. A DCAP platform therefore runs both kinds; a platform whose CAS-provisioned test fails and whose `-unsafe` test passes runs the `-unsafe` trustedzones alone. The platform is unsafe-only (`utils.unsafe_only_platform`) while an `-unsafe` test holds a pass and every other integration test of the counted handles holds none, failed twice in a row or more (the test and its retry) and is not due to run again. A handle counts once it is bound to its PoX, whatever its wallet holds (no handle waits for gas); one whose RPC does not answer and one whose construction raised do not. On an unsafe-only platform a handle without an `-unsafe` trustedzone (a testnet loaded without its twin) stops: no tick of matching, no integration test, each stop logged once (`The platform runs the -unsafe trustedzones alone and this network has none: ...`). The rule is read at each look and a stopped handle looks again every 60 s: once a CAS-provisioned test passed or is due again (a stopped network's own at its retry's time, its tests run again then), the handle goes on. The names it runs are logged at start (`Platform meets dcap and sgx: runs ...`), and the run of an order whose image metadata names another trustedzone (field 2) ends with a refusal, the reason logged. Mainnet has no `-unsafe` network. An order's enclaves run with the LAS of a trustedzone tree that passed the integration test; the `etny-las` of the dApp's own tree is never pulled and never started, and a tree without one is served. The pass keeps the LAS reference it ran (`localhost:5000/etny-las:latest`) in `node/<network>/las-tested-<trustedzone>.yml` and, in `node/<network>/las-tested-<trustedzone>.id`, the tested tree with the image ID of its LAS, the one the agent read when it pulled the tree (`{"tree": <tree>, "id": <image ID>}`), and tags that image `localhost:5000/etny-las:tested-<trustedzone>`; the order's LAS image name is tagged from that ID, asked of docker by ID, before the first `up` (logged as `The LAS of <trustedzone>'s tested tree runs this order's enclaves`). An integration test and a memory probe run the LAS of the tree they start, a tree of the image registry's trustedzone table. Every las service starts as the agent's template starts it: `/las_entrypoint.sh` with `/usr/local/bin/las -a 0.0.0.0`. A pass replaces what an earlier pass kept: a tree whose compose has no las service leaves an empty LAS file and no ID file, and a pass whose LAS ID was not read keeps neither file. A trustedzone without a test of its own takes the tested LAS of one with the same platform requirement; a recorded pass loaded at start without a kept LAS of its tested tree runs its test again, and so does one whose tested LAS docker is found not to hold (logged as `The tested LAS of <trustedzone> (<image ID>) is not held by docker; its integration test runs again`) and, where docker holds none for a trustedzone the node runs and no kept ID made a test due, the passed test that covers it (`No tested LAS of <trustedzone> is kept; its integration test runs again`). While docker holds no tested LAS for a CAS-provisioned trustedzone the node runs, whose tested tree has a LAS, the node takes no order on that network (`docker holds no tested LAS of a trustedzone it runs`). Under `SKIP_INTEGRATION_TEST` that stands until a tested LAS is kept by a start of the agent without the setting: the reason ends `; SKIP_INTEGRATION_TEST runs no test that would keep one`, and no test is made due. An `-unsafe` trustedzone runs without a LAS and needs none. The agent runs no `docker image prune`. At every environment's start the agent reads the records and tested LAS files of every network folder under `node/` and names every image they keep and its own registry image again by their IDs; for each tree that left its record (one it cannot read keeps what it names: nothing is removed then) it removes the tree's holder names, each of the form's references under `localhost:5000` that still names the tree's image, and an image only where no name holds it and the reads of the registry image's and the object store's IDs answered: nothing another network keeps, never the registry image or the object store's image. A tree whose images a drop could not remove stays in `node/<network>/.enclave-images-leaving` (the newest 15) and is tried again at the next start. The LAS is in no enclave's measurement.

No service of a file the agent writes, an order's, an integration test's or a memory probe's, is privileged. Each is given the SGX device nodes the host holds as the file is written, whatever `privileged` and `devices` of the compose it was read from hold: `/dev/sgx_enclave`, and for `las` also `/dev/sgx_provision`, without which the LAS gives no quote (on a host with `/dev/sgx_enclave` and no `/dev/sgx_provision` the tests of the CAS-provisioned trustedzones fail). On a host of the out-of-tree driver, which holds `/dev/isgx` and no `/dev/sgx_enclave`, each service is given `/dev/isgx`; this case is written and was not run. A service for which the host holds no node is written without `devices`. An order's `etny-securelock`, whose image and command are the dApp's, is written with `cap_drop: ["ALL"]` and `security_opt: ["no-new-privileges:true"]`: its container holds no Linux capability and gains none, whatever its compose holds, and a dApp's program that needs one (to bind a port below 1024, to change a file's owner) gets none; its network is the other services'. A handle's start logs the nodes the host holds (`SGX device nodes of this host: /dev/sgx_enclave, /dev/sgx_provision`, or `none of /dev/sgx_enclave, /dev/sgx_provision, /dev/isgx`).

Each network runs on a thread of its own, whose idle loop makes a pass every block time: the tick of matching, the IPFS clean-up and peering and, while no order, integration test or probe runs on any network, the integration tests that are due. One order, integration test or probe runs at a time, under the task slot, which a network tries and never waits for: a handle is built without it, and an integration test or a probe fetches its compose and its image tree first and only then takes the slot where it is free and the node's orders on every network were read, its start's tests run by the idle loop once it is where another network holds it. On a node that holds an offer (PoxMatching counts its heartbeats) or an acceptance of a hand-over, the start's tests are left to the idle loop, after its first pass's heartbeat; on any other they run as the handle is built. While a test or a probe runs, the tick an order's run makes goes on beside it, the slot's heartbeat with it, every 60 s (in its fetches as in its start and its wait), and the open members' windows of the orders' files are looked after; so it does beside the other waits of a pass: after each of its duties on the chain, while it waits for an answer of Kubo's API, of a gateway or of the object store, for a docker command (the restart of a local Kubo's service aside, 180 s at the most) and for the integration test of another network, and between the entries the IPFS clean-up judges. An object a test or a probe wrote is read, and the integration bucket removed after one, within 120 s each; a `context_test.etny` that is not read by then, or to whose read the store gives no answer, ends its test with no result and judges nothing of the image (logged as `Integration test of <name> produced no result: the object store gave no answer to the read of context_test.etny, which its enclave wrote.`), the other objects of a test count as not written then, and one a probe wrote ends its size as not judged. A test or a probe gives way to an order of the node that appears on any network of the process (each bound handle reads `ordersOfNode` at the newest header), to the successor of a hand-over the node accepted meanwhile that falls due within its bounds, and to an announced hand-over that waits for the node's offer to state the announced order's GFLOPS (no offer is replaced while a test or a probe runs, and none starts while the hand-over waits for that alone): every 10 s of its fetches, which end as at their deadline, before each step of its start and each pull in it, and every 10 s of a pull and of its wait, but neither in the pull of the docker registry's own image (600 s at the most) nor between the slot's taking and the start (the object store's `up`, the removal of an earlier environment, the bucket's preparation), it ends, its environment and the integration bucket are removed and the slot is free for the order; it counts as no failed run, its backoff stands, and it runs again once the order is over (logged as `Integration test of <name> gives way: ...` and `The memory probe gives way: ...`). One that finds the node's orders on a network not read before it takes the slot takes none and is tried again 60 s later (`... gives way: the orders of the node on <network> were not read; it is tried again in 60 s, ...`). Once a day the agent stops and starts each network's thread again by itself: an idle network at once, one with a running order after that order, while the others go on.

## An order's run

The registry an order's images are pulled from runs from the image ID of `registry@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373`, which the agent also names `etny-agent-registry:<that digest>`. The agent keeps the image's ID in `node/registry-image.id` and asks docker by that ID first at a process start. Where an order's images are pulled, the agent runs the registry container from that ID on `localhost:5000` and pulls once the registry answers `GET /v2/` there with status 200, asked every 0.1 s (each request at most 2 s, through no proxy) for at most 30 s after `docker run` and within the start's deadline; the log line `Pulling the enclave images of <tree> from the registry, which answered <seconds> s after its start` gives the wait, and no answer by then ends the start with `the docker registry did not start - it did not answer GET /v2/ within 30 s`. A `docker pull` that exits other than 0 is logged and run once more 2 s later; the second failure ends the start with its error, or, where the registry does not answer `GET /v2/` within 2 s after it, is the registry's failure, whose start has its second try; a pull ended at its time limit is not run again. The agent makes sure docker holds the registry image at its start and before it starts an integration test; while docker does not, it pulls it from Docker Hub at most once every 900 s and for at most 600 s, outside the lock of its state, holds each due test back for 60 s at a time, and logs each change of that state once with the last line the pull printed. No text of a request is quoted into a result or a log line beyond 64 characters.

The run below is reached by an order the node placed once it is approved (section "The placement"), by an order another party placed on the node's offer (a reserved order, approved at its placement), and by an order in progress a process started again takes up (below, "An agent started again during an order"). The run (`process_order`) reads the order's start deadline, takes the order's image as the placement holds it (its compose stored under its CID, whose bytes give the CID, and its tree a directory the agent extracted; neither is fetched again), fetches the order's challenge, code and input, prepares its bucket, starts its enclave environment, runs the order once its enclaves are up, pins and posts the enclave's result and removes the environment. An image the node does not hold (an order another party placed) is judged as the placement judges a request's image, by the image registry's record of its tree (a certificate, and metadata1 field 3 its compose), and its compose and tree fetched again until each is held, within the order's start deadline: a fetch that cannot end by then ends the run as one whose environment did not start (`Order <id>: its image (tree <cid>, compose <cid>) is not held; it is judged and fetched within its start time-out` at INFO first). The certified build of its trustedzone that its image tree holds is the one the placement found (section "The placement"), read with its compose from the node's own files; for an order another party placed it is found, and its compose fetched, in the same way within the order's start deadline (`Order <id>: the certified build of <name> its image tree <cid> holds is looked up within its start time-out` at INFO first): a tree that holds none ends the run with `Refusing order <id>: its image tree (metadata1 field 1) holds no certified build of the trustedzone <name>`, and a build not read by then, or whose compose the node cannot take, ends it as one whose environment did not start. Each end before the start is one line at ERROR: `Refusing order <id>: <reason>` for a refusal or `Order <id>: Task execution failed, <what>`; and each is the node's own closing of the order (`order_run.close_order`): `_addResultToOrderV2(orderId, result, cover)` asked of the wallet's queue under the key `close:<order>`, the result `v3:` and that line (characters outside printable ASCII taken out, at most 2,768 bytes, which the stored grammar reads as no transaction), the cover the one `sessionOf` answers (zeros and zero heads with no start), its gas limit the gas table's `gResult` (`gResultSession` for a session request) and the estimate, held by the order's gas wait alone, asked only where the order is PROCESSING, and looked at every 5 s, asked again where it ended, the heartbeat going on meanwhile, until the chain holds the order CLOSED or CANCELED (`Order <id>: the node's closing is posted in block <n>; ...`).

Once the enclaves are up the order's run is one object (`node/order_run.py`, `Run`): its state is data (the order, its bucket, the start object read, its end), its step one tick every 5 s, each read with its own try, one that gives no answer being no answer, looked at again at the next tick. The bucket is read every tick: `transaction.call` within 256 bytes, and, until it is read, `session.wallet.proof` whole within 1,024 bytes and by its grammar (`v1:<order>:0x<40 hex>:<1 to 256 bytes of hex>`, lower case, nothing around it, the order the run's; an object of another form or order is not sent). Once read, the start (`start(orderId, taskWallet, attestation)`) is asked of the wallet's queue (section "The wallet's sends") under the key `start:<order>`, its gas limit the newest gas table's `gStart` (`gStartSession` for a session request) and the estimate, held by the order's gas wait alone (the base fee and the pricing's priority fee above the order's gas price cap; none on a chain without a base fee or under a cap of 0), asked again at the next tick where it ended (a refusal at its estimate among them) while no start is recorded, and not where a start of another task wallet is; the start window ends nothing once the enclaves are up. The order's status, `orderTerminatedAt` and `sessionOf` are read every 60 s, and the heartbeat runs every 60 s. Until `transaction.call` is read, the trustedzone's container is looked at every 10 s (the securelock's ends nothing): a trustedzone the CAS refused (`CAS sent an error` in its log, whether docker runs it again or not, or an exit with status 1, the trustedzones' end where their CAS check got no answer) is started again while the start window lasts and no start object is read, where its compose names a CAS: `docker-compose.yml` is written anew with `SCONE_CAS_ADDR` the registry's next member that answers and attests (the sweep from the place after the refused member's validator), and the trustedzone alone is made anew (`up -d --force-recreate --no-deps etny-trustedzone`); a trustedzone that does not run once the window has passed or the start object is read ends nothing, one line at WARNING saying so (`Order <id>: its trustedzone does not run and no transaction.call is read; ...`). The wait for `transaction.call` is one: it ends 300 s before the order's result deadline, the earlier of the order's end (`orderPlacedAt` plus its hours) and its termination (`orderTerminatedAt`), plus the pricing's `epochSeconds`, counted by the newest header's time at each read of the chain, so that a termination read meanwhile moves it. The enclave's stored result taken from its objects (below; `Order <id>: the enclave finished the execution; its result is taken (task code <c>, ...)` at INFO) is posted; at the end of the wait with none taken the node closes the order (`Order <id>: Task execution failed, no transaction.call was read by the end of the wait for it, 300 s before the order's result deadline`). The run ends once the chain holds the order CLOSED or CANCELED and no result or closing of the run is waiting or out: `Order <id>: its result is posted in block <n>; ...` at INFO where its result was mined, else `Order <id>: the order is <status> on the chain (outcome <n>); its run ends and nothing is sent` at WARNING. A run that closes looks at its closing's send every tick. Once the result is posted the enclaves are removed and the task slot is free, so the next order may begin; where the result names a file, the members' window of it stays open: from the time the PoX records the result, half a second for each 262,144 bytes or part of them times the registry's `validatorCount()` and one, then `limitSeconds` of the parameter set in force at the order's approval (where none is, the figure of the network's chain: 600 s on chain 8995, the bloxberg pair; 360 s on chains 80002, 137, 4441 and 11155111 and on a chain of no row). At its end `validatorCount()` is read once more: where the registry counts more validators than the files were counted with, they are counted anew with that count and the window stays open to the later end (`Order <id>: the network counts <n> validators at the end of the members' window of its files, more than its files were counted with; the window is counted anew`), and a read with no answer leaves it open to the next look. Until it is over Kubo's garbage collection stays held off, the pins of `result.txt` and of the output rows' objects not recorded yet are tried on and the validators' IPFS nodes are looked at every 60 s (`Order <id>: its result (task code <c>) is posted; the members may refund the order for its file (...) until <time>, ...` at INFO), with one line at WARNING from half of the window on where no validator's IPFS node is connected.

Once an order is judged: every order whose run ends (its result posted, the node's closing posted, a closing before the enclaves are up among them, or the order closed on the chain otherwise) enters `node/<network>/verdicts.json` (`node/verdicts.py`) before the line its run ends with, and a process started again reads that file. Every 60 s, in the idle loop and in an order's run alike, the newest header is read and, at its block, `settlementOutcome` of each order the file holds; once it is not 0 the order leaves the file, which is written first, and one line tells it, its other reads made at that block: `Order <id> is paid (the verdict of <time>: task code <c>): <h> hours billed, its work <w> wei and its serving gas <g> wei credited to the payout address the node had at its settlement; <r> wei refunded to its data owner; the ledger balance of its payout address now, <address>, is <b> wei`. In place of `paid` a line says `paid a part` (outcome 2 of a verdict that billed the order to a bound: its whole hours to that bound, `billed to <time>`), `refunded`, `expired`, `rejected` or `reclaimed`; an order that is not paid says `nothing is credited to the node` in place of its hours and its credits; the verdict's word names its fault by its name (`fault NODE_FAULT`, `NOT_RUN`, `NEVER_STARTED`, `LIVENESS`), `BAN`, `STRIKE`, `LIVE` and the task code where they stand, and a line names no verdict where none judged the order; `its payout address now, <address>` is the one the PoX answers at that block, `the node itself` where the node names none: an order settled before that address changed is credited to the earlier one. The verdict's word and time are `verdictOf`'s, the hours, the work, the serving gas and the refund the reader's `settlementOf`, the bound `orderPaidUntil`'s and the balance `balanceOfLedger` of `payoutAddressOf` the node, in the token's weis. A paid order whose verdict names no fault, ban or strike is told at INFO, any other at WARNING. An order whose outcome stays 0 stays in the file and is told once a day from its entry (`Order <id>: the chain holds no outcome of it <n> days after its run ended (<time>); it stays in verdicts.json, its outcome read every 60 s`); a read the chain does not answer is made again at the next minute, with no line.

An agent started again during an order: the run's state is its file, `node/<network>/orders/<id>/run.json` (`order_run.RUN_FILE`): the order, the PoX, its bucket, what the agent stages for it (the bucket's objects and the files of the order's folder), the start object read and the block its start was mined in, the restarts for the registry's next member, `transaction.call` read, the stored result taken, the receipts' highest block, the blocks its result and its closing were mined in, the keys of the sends asked of the wallet's queue, the ends of its sends refused or reverted counted by key, those of its sends taken off their nonces while the gas wait held them counted by key where there are any (`cancels`; an output row's until the chain holds the row), and the end, with the end the members' window of the order's files where one opens (`window`: the time and the bytes of `result.txt` it is counted from, its `limitSeconds`, its end once every output row on the chain is in the count of the order's files and the registry's `validatorCount()` is read, and the rows whose stored object's pin was not recorded). It is written whole (a stop leaves the file before a write or after it) before the bucket is prepared, before each send of the run is asked of the queue, whose key it then names, before each start of the trustedzone for the registry's next member, and at the end of each tick where the state changed; a write that fails takes no step until one succeeds. At most 65,536 bytes of it are read (`RUN_FILE_MAX_BYTES`): a text above that is said before it is written (`Order <id>: its run file passes 65536 bytes, the most the agent reads of it at a start: started again, it takes the order up as one that begins`). A process's start reads the run files of every network it serves before any handle is built, and the container `etny-trustedzone` once, and takes up one run at most, with no end and of the network's PoX: the one whose order's folder is the working directory of the compose project `etny-enclave` whose `etny-trustedzone` is running, else the first whose file holds `transaction.call` read and whose order the network's `placement.json` names; such a run needs no container, since the enclave wrote its end. Neither is taken up where its enclaves were given no file of an object store user, or where one of those files is gone before `transaction.call` is read (section "The object store"). Its network takes the task slot then, with Kubo's collection held off; the start's removal passes over the project of a run whose trustedzone runs (of the fixed names it removes `etny-validator` and `registry` alone), the handle's construction makes no clean-up pass, and no integration test or memory probe of any network runs before the order: the run goes on from its file once the placement takes the order up, nothing of it fetched, removed, cleaned or started, its sends asked by their keys, so that a send the queue's file holds is not handed a second time, and the enclave's result, taken before the stop or still in the bucket, is posted. With no run taken up, the slot is taken for the first network whose `placement.json` names an order or a placement in flight. The slot so taken stays the network's through a construction of its handle that fails, until its placement takes it over or reads that the node holds no order there. An order whose run the start did not take up has its run file read once the placement takes it up: where the file holds `transaction.call`, the run goes on from it in the same way; where it names a start that `sessionOf` holds, the run goes on where the order's bucket holds `transaction.call` (within 256 bytes, asked until the object store answers), and where the bucket holds none the order is closed at once by the node (`Order <id>: Task execution failed, its start is recorded and its trustedzone does not run: no enclave is started for it again`); where it names a start that `sessionOf` does not hold while the wallet's queue holds the send `start:<id>` out or mined, that send's end is waited for, the two read again every block time (`Order <id>: the start its run file names is not recorded and its send start:<id> is <state>: its end is waited for within the order's start time-out, and no enclave is started for the order before it`): once it lands the order is one whose start is recorded, once it ends otherwise the run begins anew, and where the order's start time-out passes first the node closes the order. A send `start:<id>` still waiting in the queue is taken out of it and not waited for, and one out at the order's gas price cap is taken off its nonce once the base fee and the priority fee stand above the cap. Any other order of the node found at the start, with no run file, a file of another bucket or no start recorded, runs as one that begins: inside its start window from its beginning, past it closed. An order the chain holds `CLOSED` or `CANCELED` once the placement takes it up, its run file with no end, has its run gone on from the file to its end, under the task slot, before the node places again (`Order <id>: the chain holds its end and its run file holds none: its run goes on from the file to its end`): the result the chain holds is the run's own where the PoX's `orderResultDigest` is the keccak256 of the stored result or of the closing the file names, in the block and at the time `orderResultAt` gives, and the members' window of the order's files is opened with the pins not recorded, as at any run's end.

From the placement's taking of the task slot to its release at the order's end, Kubo's garbage collection is held off for every network of the process (`utils.CollectionHold`): a collection a network's clean-up asks meanwhile is skipped, with one line. The members' window of an order's files holds it off beside that from its opening to its end. The open windows are the network's, kept in the process: the handle the daily restart builds takes them up with their holds, reads their ends, tries their pins on and gives each hold back once, at its window's end, whatever `IPFS_PEER_SYNC_SECONDS` is. A process started again before a window's end takes it up from the order's `run.json` before any handle is built (`[<network>] Order <id>: the members' window of its files stands open: ...` once): Kubo's collection is held off to its end, and the pins of `result.txt` and of the rows' objects whose files the order's folder or the spool of pending pins still holds are asked until each is recorded or the window is over; of a window that is over, and of a run file that names none, nothing is held or asked. A handle that ends while its placement holds the task slot gives the placement's hold back, and the next handle's placement takes its own. The validators' IPFS nodes are read and dialled every 60 s through the order's run, the fetch of its files and the node's own closing of it included, while the placement holds the slot, but during the pull of a request's images, and while the members' window of an order's files is open, a pull included (`IPFS_PEER_SYNC_SECONDS` otherwise), and between two tries of Kubo in a fetch of the order's files: at each of those 60 s looks every active validator's multiaddrs are in Kubo's peering list, and each validator Kubo holds no connection to (`swarm/peers`) is dialled again (`swarm/connect`, 10 s an address, the first address of each before the second of any, 120 s in all). Of one validator's entry the first 8 multiaddrs of the form are taken, in the order published. A look runs on a thread of its own, one at a time: no tick of the run, no fetch and no pass of the idle loop waits for it. Where none is connected one line names those dialled (`No validator's IPFS node is connected; dialled again: <peer ids>`), said again once one was connected since. A local Kubo is set, at the agent's start and after a restart of it that brought the daemon back, to `Swarm.ConnMgr.LowWater` 25 and `Internal.Bitswap.BroadcastControl.Enable` false, as the validators' Kubo is, so that it asks every peer it is connected to for a block; a Kubo that does not hold the key answers an error, logged once, which ends nothing.

An order is run only where the strings its DO request names for the image tree, the compose and the challenge (its image metadata, exactly six fields beginning `v3`), the code and the input, where it names one, are CIDs in canonical text of at most 128 characters; the run of an order of another request ends with a refusal before anything is fetched. Nothing of these fields is trimmed, and the code and the input metadata each need a field 1.

An order's challenge is fetched before its other files and read as bytes: it is the value of `ETNY_CLIENT_CHALLENGE`, byte for byte, on one line of the order's `.env` only where it is at most 65,536 bytes of strict standard base64 (RFC 4648: a length that is a multiple of 4, the 64 characters of the alphabet, one or two `=` at its end alone, zero bits under the padding), the rule of a stored challenge (the specification's `challenge-line.json`, `rule`), and only where the request names it by its raw CIDv1 (`b` and the lowercase base32 of `0x01 0x55 0x12 0x20` and the sha2-256 digest of its bytes), the one the runners' add gives a challenge since 2026-10-01, and only where the bytes it decodes to pass the tests of a suite 2 challenge's envelope that need no key (the specification's `suite2-envelope.json`, `opener`): at least 31 bytes that begin `ECE2` and the format 1; the three identifiers of the suite and the mode of the kind; the kind of a challenge; the order id 0; the lengths, its ciphertext 17 to 4,112 bytes; and the encapsulation's last 97 bytes an uncompressed point of P-384. The cases of the CID are the `cid_cases` of `node/tests/challenge_form_clause1.json`; any other challenge (white space or a line end anywhere, a NUL, `#`, a quote, a byte outside ASCII) ends the run with `Refusing order <id>: its challenge (metadata1 field 4) is not standard base64` (or `is longer than 65536 bytes`), and a challenge named by any other CID (any CIDv0, a CIDv1 of a dag-pb node, of another codec or hash function, or of other bytes) with `... is not the raw CIDv1 of its bytes`, and one whose envelope fails a test with `... is no envelope of a suite 2 challenge (<test>)`, the test by the specification's name (`form`, `suite`, `kind`, `orderId`, `lengths`, `point`), before anything else of it is fetched and before the object store or docker is asked anything for it. The placement holds a request's challenge to the same form before the node places (section "The placement"). The challenge is read only where `lstat` reads a regular file at its name, opened with `O_NOFOLLOW`: any other entry, or none, ends the run with `... is not a file`, and a read that raises with `... is not read`. Beside the challenge the order's `.env` holds the order's id, on the line after it, the node's wallet (`ETNY_NODE_ADDRESS`) and, where the order's probe plan is forced, `ETNY_PROBE_FIRST=1`; an integration test's holds its switch, the order id 0 and the wallet. Neither holds the network's chain id, its PoX or its RPC URL: the enclaves hold their own.

An order's challenge, code and input are each fetched by `Storage.fetch_file`: the node's own Kubo at once, peered with the validators' IPFS nodes, and from the 10th second of the fetch on the gateway (`IPFS_GATEWAY_URL`) beside it, one try at a time, each try waiting 10 s for its connection and for each piece of its answer. Each try writes into a staging directory of its own, and the first whole file whose bytes give its CID is taken (a gateway's file is then added to Kubo and pinned in the background, tried 10 times 30 s apart while the file stands, and the fetch waits for neither), which ends the fetch: the gateway's answer is read no further once Kubo gave the file. Content of Kubo's the node refuses, a bound in bytes its copy reaches and its copy whose bytes give another CID (`Refusing order <id>: no bytes of its <field> give its CID`) end the fetch and the run; an answer of the gateway the node refuses, one that reaches the bound and a file of it whose bytes give another CID are not used, and the gateway is asked again 10 s later, each further such answer doubling the wait to 60 s at the most; where Kubo is asked for the file no more, its swarm pin ended with no count of the bytes it holds, such an answer ends the fetch and the run as content of Kubo's does; every other end of a try (a get that timed out, a broken answer, no Kubo connected, an answer the node's disk did not take, an error of the gateway) is tried again 5 s later over each source until the order's deadline, a look that reads and dials the validators' IPFS nodes again started, and not waited for, before each further try of Kubo.

An order's compose, the one the placement holds, is read as bytes by the agent's reader and held to the form (`node/compose_form.py`, its cases in `node/tests/compose_form_cases.json`): at most 16,384 bytes, 400 lines and 512 bytes a line of printable ASCII and line feeds (a carriage return only before a line feed); block mappings and lists, plain, quoted and flow-list values, no anchor, alias, tag, block scalar, flow mapping or document marker, a `$` only in `${ETNY_SCONE_QUEUES:-4}`; the services `las`, `etny-securelock` and `etny-trustedzone` alone (`etny-trustedzone` always), each with the keys and values of its kind. A compose outside the form ends the run with `Refusing order <id>: its compose (metadata1 field 3) is not in the form (<rule>)` before its challenge, its code or its input is fetched, a bucket is prepared or docker is asked anything for it. An order's `docker-compose.yml` (`node/<network>/orders/<order id>/`) is written from two composes of the form: the request's, which gives its `etny-securelock`, and the registered compose of the certified build its image tree holds (section "The placement"), which gives its `etny-trustedzone` and, where it has one, its `las` with that service's ports and healthcheck. So an order's trustedzone starts with the entrypoint, the command and the environment its build is registered and tested with (its log level and its heap among them), whatever the request's compose holds for it, and so does a trustedzone started again for the registry's next member or by the next process; the enclaves depend on `las` where the file has one. In the file `SCONE_QUEUES` is the agent's count where a service names it, `SCONE_CAS_ADDR`, where the trustedzone names one, the CAS resolved from the chain where the network names a ValidatorRegistry, a validator answers and its address is of the form's pattern, `restart: on-failure:20` stands for every service, and every las is started with `/las_entrypoint.sh` and `/usr/local/bin/las -a 0.0.0.0` (a pynithy tree's LAS then writes no `/var/log/las.log` and runs without its image's watchdog). A heap or stack size is 1 to 13 digits with no unit or one of K, M, G in either case, the SDKs' own rule with a bound of digits.

The `up` of an enclave environment runs with `--pull never --no-build` where the node's docker-compose takes `--pull never`. The agent reads docker-compose's version and the options of its `up` (`docker-compose version --short`, `docker-compose up --help`) once at its start and logs them. Each option of the help is read whole, its lines joined up to the next option's, so that no wrapping of the help changes the reading: `up` takes `--pull never` where it lists `--pull` with a value and names no list of values without `never` (v5.6.1's lines, and the line Compose v2 documents, whole or wrapped; 1.25.5's help lists no `--pull`). A node provisioned since 2026-10-01 holds the Compose v2 plugin as `docker-compose`, whose `up` takes `--pull never`; a node provisioned before it holds docker-compose 1.25.5 (Compose v1), whose `up` takes no `--pull`: there `up` runs with `--no-build` alone, and only once `docker image inspect` of every image the compose's services name exits 0, so that it pulls nothing; a service whose image docker does not hold starts no environment. On an engine whose least API is above 1.25, Compose v1 1.25.5's `up -d --no-build` exits 1 (`client version 1.25 is too old. Minimum supported API version is 1.40` on docker 29.9.2) and exits 0 with `COMPOSE_API_VERSION=auto` (set in a systemd drop-in of `etny-node.service` in the VM): docker-compose is given `COMPOSE_API_VERSION` where the agent's process sets it to `auto` or to a version number (1 to 3 digits, a dot, 1 to 3 digits), and not where it sets another value, which the agent's start says in one line. An integration test holds its registered compose to the same form.

An order's start has two tries inside its start deadline, and a trustedzone is started once for a bucket. Where the registry container does not start or does not answer `GET /v2/` within 30 s, or the `up` of the services other than the securelock exits other than 0 or is ended at its 120 s, everything started is removed, the removal read back, the order's bucket is prepared again (its clean-up, its creation, its uploads and its compose) and the start is made once more, those services first and the securelock after them; a second such failure ends the run (`Order <id>: Task execution failed, ...`), as a pull that fails twice and a compose image docker does not hold do at once. An order's LAS is tagged from a tested one before those services start; where docker holds none, gives no answer or refuses the tag, that step alone is made once more 2 s later, nothing being started yet, and its second failure ends the run (`... the order runs on no tested LAS - ...`). Where the securelock's `up` fails with the other services up, its container alone is removed and its `up` run again (`--force-recreate --no-deps`); where that fails too, or the start deadline passes meanwhile, the order is not closed for it: one line at WARNING says so (`Order <id>: its run goes on without its securelock (...): ...`), the order's start is sent as any order's, and what the trustedzone signs, its own end of an order whose securelock gives no ready object among it, is posted. For 86,400 s (`REFUSED_BUILD_SECONDS`), or until a run of that image tree starts its securelock, the node places on no request of the tree and accepts no hand-over of it, and its place on a reservation of it waits; the same line says so, and a start of the agent ends it. An integration test's and a memory probe's start has one try.

Every docker and docker-compose command has a time limit at which its process group is ended (SIGTERM, then SIGKILL 10 s later): 15 s a read (5 s the `docker inspect` and `docker logs` of the enclave waits), 120 s a change, 120 s an `up`, 600 s the registry image's pull and the object store's `up`.

An order has one deadline up to its enclaves' start: its approval (`orderApprovedAt`) plus the start time-out frozen on it (`orderDeclared`'s `startTimeoutSeconds`), both read at the newest header until each answers and neither is 0, counted by that header's time and carried on by the node's clock; it ends nothing after the enclaves are up. Each fetch try (the swarm pin, the get and the gateway's tries and the waits between them), each call of the object store and each request of its client, the chain reads after the preparation, the registry image's pull and the docker commands of the start take what is left of it, and the run ends when it passes, with `Order <id>: Task execution failed, the enclave environment did not start within the order's start time-out of <n> s from its approval` (`... the enclave environment did not start by its deadline` where a step of the environment's start ends at it). An integration test's fetches end 3,600 s from its begin (`ORDER_FETCH_SECONDS`) and its start 900 s (`ORDER_START_SECONDS`) from the end of the fetches, and its compose and image tree take the bounds in bytes of an order's image: a test whose fetch is ended at its deadline or its bound fails. The CAS resolution of an order's compose and the backstop's re-run of an integration test before the order's fetches (its registry read, registry image pull, fetches, start, enclave wait and reads, the test ended there counting as failed) take what is left of the order's deadline as well; the removal of the test's environment and bucket takes its own bounds. A get's body is read until the deadline alone: a timer shuts its socket down then. Past the deadline inside the start the order's containers and networks are removed by the project's label, the registry with them.

The gets of an order and their bounds in bytes, each counted on what the get writes: the challenge 65,537 bytes, and the code and the input each `fileMaxBytes` of the parameter set in force at the order's approval (104,857,600 bytes, `ORDER_DATA_MAX_BYTES`, where none is in force). The gets of its image, which the placement makes: the compose 16,385 bytes and the image tree 2,147,483,648 bytes (`ORDER_TREE_MAX_BYTES`), which also bounds the size its root states (Kubo's `files/stat` of the root: `CumulativeSize` of a directory, `Size` of a file), read through Kubo before the tree is fetched. An integration test's registered compose is held to 16,385 bytes and its registered image tree to 2,147,483,648 bytes (`ORDER_TREE_MAX_BYTES`). These bounds are constants of the agent, which no setting changes. Each answer holds at most what is left of its bound and its archive's framing: 4,096 bytes, and for a directory 2,048 bytes for each member up to the 65,536 members an unpack takes. A get that reaches its bound is ended, what it staged removed, its pin released, and the order refused with `its <object> holds more than <bound> bytes` (`... states <n> bytes at its root, more than <bound>` for the stated size, `... was sent as an archive longer than <n> bytes, ...` for an answer); a get that ends without its content gives back the bytes it counted.

The swarm pin made for a get with a bound in bytes is watched every 10 s once it has reported its first block: the bytes of the object's own DAG Kubo holds are held to what is left of the bound, a 64th of the bound and 1 MiB, and where they pass it the pin is ended and the order refused as at its bound. The count is the agent's own walk of the DAG's blocks (`Storage.local_size`): from the root, each block is asked once however many links reach it, a raw block by `block/stat` (its `Size`) and a dag-pb block by `block/get` (its bytes, at most 2 MiB, and its links, read by one strict rule of the dag-pb messages; no UnixFS message is read), every call with `offline=true`, so that each is the read of one block Kubo holds and asks no peer, at most 8 at once; a block Kubo does not hold counts nothing and its links are not followed, and the raw blocks an earlier count of the same pin counted are counted with no call. A count not given ends the pin at that ask: a DAG the walk does not read (a block of a codec other than raw and dag-pb; a dag-pb block the rule refuses or of more than 2 MiB; more than 262,144 blocks; an error Kubo answers), or a walk not done within the ask's own bound of 20 s (each call is given what is left of it as Kubo's time-out and the request 30 s more, a chosen margin: an ask ends within 20 s where Kubo ends its calls at their time-out, and at most 30 s later, 50 s, where Kubo gives no answer then and requests ends the call). Such an end is neither a refusal of the content nor a failure of the providers, which are not redialled, and the fetch makes no further swarm pin of that CID: it asks the gateway where one is configured, whose answer is counted as it is written, and ends where none is. The 20 s are a chosen value.

After an order's start the run reads the order's input rows and stages the files they name (`node/order_rows.py`). At each tick it reads `sessionOf` once at the newest header and the PoX's `InputRow` logs of the order in the block its `lastInputBlock` names, then in the block the lowest row read names as its `previousBlock`, back to the last position held, one `eth_getLogs` of one block each and at most 64 blocks a tick; the rows are taken once each is read and their fold is the read's `inputHead`, else read again at the next tick. A row of at least 82 bytes whose byte 49 is 2 or 3, and that is not the pointer of no bytes, names the file `session.input.<kind>.<digest>`; nothing else of a row is read, and rows from position 1,024 on (the rows the members read) stage no file. A file is asked for from the tick its row is read until the node holds it, an output row of the session answers the row (its ack, bytes 1 to 8 of the row of `session.output.<p>.proof`, read as 64 bits) or the session is closed. Files start in the order of the positions: one of kind 2 while fewer than 16 run, one of kind 3 once no other of kind 3 runs, and none past one of kind 3 that is not in hand. A fetch runs on a thread of its own: an object already in the bucket is not staged again; else the size the file's root states is read through the node's own Kubo (`files/stat`) and held to `messageMaxBytes` of the parameter set in force at the order's approval (20,971,520 where none is), a raw block to 262,144 bytes and the files of the input rows from position 0 to the file's own, the lowest no output row answers, to 1,073,741,824 bytes together, as the members sum them: each position counts the size its file's root states, a file two rows name at both, whether the file is staged, was staged or is being fetched; one whose row names no file or whose root is not read counts 0, and so does one whose file the node left, where the members count the size its root states; nothing of a later position counts, so that the node stages at the edge at most the files that run at once beyond the bound (sixteen raw blocks and one tree); the file is read through that Kubo (`cat`) into the order's folder within that size (one that holds more bytes than its root states is refused), and staged only where its bytes give the row's pointer (`Order <id>: the file of its input row <p> (<cid>) is staged as <name> (<n> bytes)`). A file refused so is not staged and said once (`... is not staged: <why>`), one refused for the sum alone asked for again where a row at a lower position names it and the sum to that position takes it (`... is asked for again: ...`); any other end of a fetch is tried again at the next tick; a file not in hand 60 s after its row was read is said once with its position. The same pointer in two rows is one object, removed from the bucket once output rows answer both, and staged again for a row read after that which names it, also where its removal or the end of its fetch is still to come. The run's file keeps the positions answered and staged and the size of each position staged (a file without the sizes gives the staged bytes as one number, which counts from the last position it names staged on), so that a run taken up stages no file twice and sums as the process before it did.

The run sends the output rows the trustedzone stages, a session's and a plain task's alike. At each tick it reads the frames `session.output.<p>.proof` from `sessionOf`'s count of outputs on, at most 256 a tick, each whole within 2,048 bytes (above it: one not there) and held to its grammar (`v2:<order>:<position>:<row hex>:<signature hex>:<kind>:<digest>`), its order and its position alone; nothing of the row or of the signature is read for a send. A row's stored object (kind 2 or 3) is read from `session.output.<p>.bin` into the order's folder, its size first, within `fileMaxBytes`, whatever the sum of the answers read: one not in the bucket holds the row back, and the rows behind it; one above that bound is not pinned and the row goes; its bytes held to the frame's pointer are pinned and announced (`Storage.pin_file_deferred`, where the pin cache does not record their CID), the row sent once the pin is recorded or 30 s after its ask; a pin not recorded is asked again once the attempts of its ask are over (ten, 30 s apart; no sooner than 300 s after the ask), whether its row landed or not, while the run lasts and then until the members' window of the order's files is over, from the object's file in the order's folder (`orders/<id>/rows/`), which is removed once the pin is recorded; bytes that give another CID are not pinned and are read again at each tick while the row waits, and the row goes all the same. The rows go strictly in position order, one row a send, `addOutput(orderId, row, signature)` as the frame holds them, asked of the wallet's queue under the key `row:<order>:<position>` (its test: `sessionOf(order).outputs` above the position), its gas limit the newest gas table's `gRow` and the estimate, held by the order's gas wait alone (none from the order's end on, 120 s earlier for a session request, nor from its termination on where that is earlier). A send that ended is asked again while `sessionOf`, read 8 blocks below the head, holds the session running, three sends of a row at most where each before ended refused or reverted; once `sessionOf` holds it closed no row is asked any more, nor once the order's sends ended refused or reverted eight times in all or one row's three times (`Order <id>: ...; no output row of it is sent any more, and its result is sent without them`). The run's file names a row by its position, not its key: the next position to ask and the members' running count of the order's files, each row's objects from the time of the block its send was mined in, with the count of the rows it holds (`counted`): the rows enter it in their positions' order, and one the process did not see land, its send mined while no process ran, is read from the chain (its block from the order's `OutputRow` logs, its state objects from the `StateCommitted` logs of its transaction) with the sizes of its objects as the order's folder, the bucket or Kubo gives them, a look asking for no size once 30 s have passed since its first and the next going on from there; a file without `counted` is counted anew from position 0; a run taken up reads the frames from `sessionOf`'s count on and asks their sends again by their keys, and asks the pins not recorded of the objects of the rows below that count again, in the run and then in the members' window, from the files the node still holds (`orders/<id>/rows/`, the spool of pending pins). No row is asked before a start of the order is recorded: where none is, the start goes first. The result is sent once no row below the count its `transaction.call` states is held back, waiting for its pins, not asked, waiting (but where its estimate refused it), out, or mined and not seen landed, and none is missing from the chain whose frame is not read yet: not in the bucket, outside its form, or not answered by the object store. Once the session is closed or the order's rows stop, no row that is not read holds it. From the end of the wait for `transaction.call` on, 300 s before the order's result deadline, no row holds the result: the rows below that count that are read are asked then with no wait for their pins, and the result after them whatever rows wait (`Order <id>: the end of the wait for its transaction.call is reached with output rows below position <n> not on the chain: ...`), so that an order whose row cannot be read ends: where the PoX refuses the result, none of the order's sends is out, no send of a row the call counts waits in the queue and `sessionOf` contradicts the call, the node closes the order. The members' window of an order's files counts its rows' objects before its result, and Kubo's collection is held off, the validators' IPFS nodes looked at, until the last of those windows is over, whatever the run's end.

A row's records are read from `session.output.<p>.commits` before its objects: none where the bucket holds no such object; within 32,768 bytes the compact JSON array of 1 to 16 records, each of the eight members `enclave`, `keyHash`, `cid`, `expectedVersion`, `previous`, `signature`, `callerUsed`, `owned` in that order and of their forms (`cid` a canonical CID of a pointer kind; `expectedVersion` a whole number of 0 to 9,007,199,254,740,991, whatever its literal); no signature is recovered. An object the store does not answer for is not read as absent, and one outside its form is said once (`Order <id>: its session.output.<p>.commits is outside its form (...); its row and those behind it wait, and it is read again at each tick`): either holds the row back, and the rows behind it, since the PoX takes such a row neither with its records nor without. The state object of each record, `state.<cid>.enc`, is a file of the row after its stored object, read within `fileMaxBytes`, held to its CID, pinned and announced as an answer's object is, inside the same wait of 30 s; one not there holds the row back, one whose bytes do not give its CID is not pinned and the row goes. A row with records goes alone, `addOutputWithCommits(orderId, row, signature, commits)`, its records in their order, each as the PoX's `StateCommit` (`enclave`, `keyHash`, the kind and digest of `cid`, `expectedVersion`, `signature`), its gas limit the larger of the table's figure (`gRow`, `gCommitInRow` a record, `gKeyFirst` a record whose `expectedVersion` is 0) and the estimate, the figure alone where the estimate is refused behind the row it follows (the row before it, or the start) waiting before it, out or mined. A plain task's rows, its saves and its rows that are no save, are sent as a session's, by their frames, before its result, which its `transaction.call` covers.

The run brings the states the order's program asks for. At each look into the bucket (every tick) the names `state.want.<cid>` are listed in ascending order and each name not taken yet is taken once its body is read (at most 128 bytes): at most 1,024 names an order, a name counting when it is first taken, whatever follows (`Order <id>: the states it asks for past its 1,024th name are left: past 1,024 names`). A want is served where its body is a CID in canonical text and its name's `<cid>` is that text; any other is left, said once. A want whose `state.<cid>.enc` stands in the bucket is served, whoever wrote it, and not fetched; any other is fetched on a thread of its own, one want after the other, only while no file of the order's messages is asked for and not in hand (a fetch that runs is ended then, and begun again after it): the size its root states is read through the node's own Kubo (nobody serving it: asked for again at later looks), held to `fileMaxBytes` and to 1,073,741,824 bytes of the order's states together, its bytes held to the size its root states and to the CID and written as `state.<cid>.enc` (`Order <id>: the state <cid> it asks for is staged (<n> bytes)`), else left with one line (`... is left: <why>`). Nothing of the order waits for a state, and the run removes no want and no state object. The names taken and the bytes staged stand in `orders/<id>/states.json`, read within 65,536 bytes, so that a run taken up counts none twice.

A reserved order is run as any order, and its run reads its windows (`node/order_windows.py`). From its first tick `orderReport(orderId)` is read until it answers `recorded` true; of an order that is not reserved nothing more is read. Of a reserved one both windows are read of its data owner (`_getOrder`'s `downer`, the reservation broker that posted its request), never of the broker the PoX names: `succeededHandoverOf(orderId)` at each tick until it answers `found` (`Order <id>: it succeeds order <p> in the window of blocks <from> to <to>; ...`, or `it succeeds no window` where `toBlock` is 0), and `handoverOf(orderId)` with the order's reads every 60 s, the order's own window where it answers `found`, the order itself as its predecessor and `toBlock` not 0, kept for the run once a head the run read reached its `fromBlock`. Of a window it succeeded, the predecessor's inputs it reads no answer to are its replays: at each tick, at the tick's newest header, `sessionOf(predecessor)` and the predecessor's `InputRow` and `OutputRow` logs, each walked back from its last block by each row's `previousBlock`, one block a query and at most 64 new blocks a tick a direction, taken only where every position is read and each direction folds to its head; the inputs at positions below 1,024 (the rows the members read) of 114 bytes, `0x03` first, naming the predecessor and a pointer kind of 1 to 3, whose position no output row, whatever its own position, of 119 bytes with `0x02` first acks, each ack read as 64 bits. Each is staged as `session.replay.<seq>`, by its row's own seq, the object its pointer names fetched and bounded as an own input's file; a seq of 256 or above, a CIDv0 and the pointer of no bytes stage nothing, nor anything where the two orders' requests name another `trustedZoneKey`. The replays' files stand before the order's own in the queue of files, in the predecessor's order, until an output row of the order answers an own input, and behind them from then on; each is asked for until an output row of the order acks 2^63 + its position (an answer or the notice 54), a later read shows the predecessor answered it, it is left, or the run ends; their bytes are not counted with the order's inputs, and an object staged for one stays in the bucket. The agent decides no switch: its replays test no window, no closure of the predecessor's session and no `toBlock`; the run holds its head to the succeeded window's `toBlock` for the notice and the fail of a missed window alone (below). A run taken up reads the acks of the rows that landed before it from the order's own `OutputRow` logs before it stages a replay. Inside the order's own window, from its `fromBlock` to its `toBlock`, no gas wait holds a send of the order and each takes the network's price whatever the order's cap (a price above `MAX_FEE_PER_GAS` waits), the sends waiting or out at the first head inside it priced anew at that tick; above `toBlock` the cap and the wait stand again. Once the kept window's `toBlock` is passed no output row not signed yet is signed until `transaction.call` is read, and then the rows below its count of outputs go before the result and none at or above it (`Order <id>: its transaction.call covers <n> output rows: no row from position <n> on is sent, its frame staying in the bucket`).

A window the order succeeds that passes its `toBlock` with the predecessor still its reservation's current order is missed, and the successor's node sends its `fail(id, predecessor, 8)` (`HANDOVER_MISSED`; `node/missed_window.py`), on a chain with a base fee its `notice(id, predecessor, 8)` first. Every read and both sends are of the order's data owner: with the order's reads every 60 s, from the first whose head is above `toBlock`, `orderReservation(predecessor)` once, `hasBaseFee()` of the pricing its `pricing()` names once, `reservationOf(id)` and `params()` at each look; the look ends where the reservation names another current order or none (`Order <id>: the window of order <p> is closed: ...` but where the node's own fail was read mined), at the refusals `not failable`, `unknown order` and `not the reservation's order`, and at the run's end. The node sends from the first head whose count, (head less `toBlock`) x `blockMillis` / 1000, floored, is above twice `brokerGraceSeconds`, the fail where the broker's pricing has no base fee, else the notice, and the fail from the first head whose count is above twice the grace and the PoX's `noticeSeconds` once a notice stands (its own mined, or the notice read by `eth_call` from the node refused `order noticed`); `not due` and `notice required` are asked again at the next look (`Order <id>: the window of order <p> passed its toBlock <t> with reservation <r> still naming it current; the node sends ...` once). On a chain with a base fee both are held to the predecessor's gas price cap: under a cap above 0 on an EIP-1559 network at the capped fields and only while the newest base fee and the pricing's priority fee are at most the cap, on another network only while `GAS_PRICE` is, under a cap of 0 at the network's price; no notice and no fail is signed above the cap: while the cap's wait holds, one that is out is taken off its nonce by a transfer of 0 from the wallet to itself (section "The wallet's sends"), one waiting is taken out, and each is asked again under the cap once the wait is over. When the look ends because neither applies any more one that is out is taken off its nonce at once; one at the capped fields that is out at the run's end may still be mined and credited, and is taken off its nonce once the base fee and `MAX_PRIORITY_FEE_PER_GAS` stand above its max fee. Each is asked of the wallet's queue under `notice:<predecessor>` or `fail:<predecessor>`, which the run's file names first, its estimate and a quarter its gas limit, and counted in none of the order's own ends; one that ended reverted or cancelled is asked again twice at most, counted in the process. A send mined says the credit its receipt's `KeeperRefunded` names, the token weis the broker transferred to the node's wallet (`Order <id>: its fail of order <p> is mined in block <n>; the broker credited <c> wei of the token to the node's wallet`): the predecessor's `gNotice` or `gFail` at its frozen factor over the gas level of its template version (`keeperCreditOf` divided by that level), not a limit of the send's gas, at most what its source holds, the window's deposit for an announced window not dropped (what is left of it beside the result's share), else the reservation's allocation. A termination of the predecessor by the broker at or before `toBlock` with the successor placed drops the window: the fail then applies the switch, records no failure on the predecessor's node and is credited from the allocation.

What Kubo holds of a tree whose fetch its deadline ended (the blocks of a pin that landed, or of one ended before it landed) is held by an MFS reference of the tree's root, `/ecld-held/<seconds>-<cid>`, made before the fetch releases its pin, so that a later fetch of the tree fetches only the blocks the hold did not keep; Kubo keeps a referenced tree's blocks through every garbage collection while it collects everything else. The holds stand in Kubo across restarts of the agent and are bounded by one pass, made before every garbage collection the agent asks and before a hold is made, which lists them in Kubo and measures their trees (the agent's walk of each tree's blocks, as the pin's count above, ended once a tree's count passes 3 GiB), 60 s in all for its listing and its measurements where Kubo ends its calls at their time-out (each call is given what is left of the 60 s as Kubo's time-out and the request 30 s more, so that the listing and the measurements end within 90 s where Kubo gives no answer at its time-out, and each removal after them within 90 s): it ends a hold that is 24 h old (so a hold past its age ends at the first pass after it, the next collection or the next hold), a hold whose name is no hold's or states a time ahead of the clock, a hold whose tree's bytes it did not read (the walk did not read the tree, or its 60 s ended first), a hold whose own tree passes 3 GiB, and then, oldest first, the holds while more than 4 stand or the bytes Kubo holds of their trees pass 3 GiB together; a new hold is made only after that pass, where its own tree's bytes were read and do not pass 3 GiB and every removal of the pass was answered (a hold whose removal Kubo did not answer stands to the next pass and counts as standing). After every pass at most 4 holds stand, and their trees hold, as that pass measured them, at most 3 GiB of Kubo's blocks together. The end of every other fetch of a held tree, of a file or a directory and whatever that end (its content, a stall, a refusal, a get that timed out, its deadline for a file), ends the tree's holds, so that a tree whose later fetch ends otherwise than by its deadline is fetched again from the blocks Kubo's collection leaves; only the end by its deadline of a directory's fetch makes the tree's hold anew. A taker of the holds waits for another at most 60 s and goes on without them: a collection is then asked without its pass, no hold is made, or a fetch's end leaves the holds to the next pass. No hold holds a garbage collection of the agent off.

An environment is ended by the removal of the containers and networks that carry the project's label, with their anonymous volumes, read back: it stays marked up, and what stands is logged, until a read-back answers that nothing stands. Every removal of the agent names containers by its fixed names (`etny-securelock`, `etny-trustedzone`, `las` and `registry` at an order's start; `etny-securelock`, `etny-trustedzone`, `etny-validator`, `las` and `registry` at the process's start, `registry` before a pull ahead of a placement) and by the project's label alone. At its start the agent also removes every container whose compose project is an order's folder. Within an order, that removal is made and read back before the order's bucket is cleaned and made; where anything of it stands, or a listing does not answer, the run ends as one whose environment did not start (`the containers of an earlier environment were not removed (...)`). The last read-back of any removal of an environment that did not answer that nothing stands is kept, logged once, and no order is placed while it stands: the idle loop makes the removal again between orders, under the task slot where it is free, once 300 s have passed since the last one, and not while an order of the node is live on a network or a network's orders are not read. A listing that the deadline of an order or a test ended is no read-back, and nothing is kept of it. The start reads the registry container's removal back before any container of the compose starts, and an integration test that raises removes its environment and its bucket. The containers of a node are `etny-securelock`, `etny-trustedzone`, `las` and `registry` while an order or a test runs, `etny-swift-stream`, and the shared LAS whose name begins with `las_`.

The six refusal texts of the challenge are `is not standard base64`, `is longer than 65536 bytes`, `is not the raw CIDv1 of its bytes`, `is no envelope of a suite 2 challenge (<test>)`, `is not a file` and `is not read`.

An order's files are kept under `node/<network>/orders/<order id>/` whatever the agent's working directory; the agent removes an order's folder only with the network's state of another PoX (section "Networks and platforms"). An order runs only on a bucket the object store prepared for it: the clean-up of its bucket (`<trustedzone>-v3`) and of `etny-bucket-integration` (every object, each version and delete marker of it included, each removed by the version ID the store's listing of versions gives, `null` among them, and by its name where the listing gives none, then the bucket, and the store read back to hold no bucket of the name), the creation of its bucket (a bucket that call made) and the uploads of `payload.etny`, `input.txt` and `.env` each answer Ok, or the run ends with `Order <id>: Task execution failed, the object store did not prepare the order's bucket (<step> did not answer Ok)` before any enclave starts, nothing after that call asked of the store and nothing of the bucket read; an exception of the store's client counts as no Ok. The deadline of a preparation is the thread's that prepares: the store's calls other threads make meanwhile hold none, and an upload sends its parts one at a time from the preparing thread. Within a preparation a request the store did not take (a connection refused or reset before an answer, a status 499 or from 500 on) is sent again 1 s later for as long as the deadline lets it, and a step it ends, while it waits for the answer of a further try too, is logged as one whose requests the store did not take, not as one the store answered, and holds its bucket back as a step that did not answer Ok does; so does a step in which the store took a request, gave no byte of an answer to it for 60 s or more and did not answer it since; any other step the deadline ends holds no bucket back. The run ends as one whose environment did not start. A preparation of a trustedzone's bucket, or of the integration bucket, that did not answer Ok is kept and logged once, and no order is placed on a network that runs the trustedzone (on any, for the integration bucket) while it stands: the idle loop of such a network makes the step that did not answer Ok again between orders, with no order's files, under the task slot where it is free, once 300 s have passed since the last try, and not while an order of the node is live on a network or a network's orders are not read, each try within 120 s: the clean-up alone; for a creation the clean-up, the creation and the clean-up; for an upload the clean-up, the creation, the upload of an empty object `etny-store-probe` and the clean-up; a try whose calls each answer Ok ends the hold, and each try past the third that does not is logged as an error. An integration test's bucket is prepared as an order's (the earlier environment removed and read back, the clean-up, the creation and the `.env` upload, every answer read); a test whose bucket is not prepared fails and starts no enclave. An upload makes no bucket. One call of the store restarts it at most three times, the calls it makes and its retries of itself included.

The enclave's objects are read once `transaction.call` is (`order_run.Run`): `transaction.call` within 256 bytes by its grammar (`v3:<order>:<outputs>:<inputs>:0x<output head>:0x<input head>:<kind>:<digest>`, plain decimals, the counts at most 4,294,967,295, lower-case hex, the kind 0, 2 or 3 and the digest 64 hex digits, the kind 0 with a digest of zeros alone) and its order; `transaction.txt` within 8,194 bytes (`TRANSACTION_TEXT_MAX_BYTES`) by the strict reading of `utils.result_transaction` (0x and the lower-case hex of one legacy transaction calling `_addResultToOrder(uint256,string)` for this order, this network's PoX and chain; the cases are `node/tests/result_transaction_cases.json`); and, where the call names a pointer (kind 2 or 3), `result.txt` copied into the order's folder in pieces within `fileMaxBytes` of the parameter set in force at the order's approval, whose bytes give the pointer's CID (a CIDv1 of codec raw or dag-pb, as Kubo's add with raw leaves and chunks of 262,144 bytes names them). An object not in the bucket, past its bound, not read or whose bytes give another CID is read again at every tick until the wait ends; a call outside its grammar or of another order and a `transaction.txt` the strict reading refuses close the order at once (`Order <id>: Task execution failed, its transaction.txt ...`, the text naming the rule and nothing of the file, `utils.RESULT_TRANSACTION_REFUSALS`). The stored result is `v3:`, the transaction and, where there is a pointer, a colon and its CID; one above the PoX's 2,768 bytes closes the order. Its send: the pin of `result.txt` and its announcement are asked first (`Storage.pin_file_deferred`, 10 attempts 30 s apart, asked again while the pin cache does not record it once they are over) and waited for at most 30 s; `result.txt` is on disk before the run's file names the result, and an agent started again that finds the result named and the file missing or short reads it again from the order's bucket before its pin is asked, or, where the bucket holds none, posts the result with one line (`Order <id>: the node does not hold its result.txt (<cid>): ...; its result is posted and its file is not served`); once the result is posted, a `result.txt` whose pin is not recorded and which this process has not looked for so, the store having given no answer or the process having started after the post, is looked for in the same way at the looks of the members' window of the order's files, which counts the bytes read; a start not recorded is sent before it; then `_addResultToOrderV2(orderId, stored, cover)`, the cover `transaction.call`'s, is asked of the wallet's queue under the key `result:<order>`, its gas limit the gas table's `gResult` (`gResultSession` for a session request) and the estimate, held by the order's gas wait alone (none from the order's end on, from 120 s before it for a session request, nor from the order's termination on where that is earlier), and asked again at every tick, past the wait's end too, until the PoX holds a result, three sends at most where each before ended refused or reverted. A refusal at its estimate or a revert ends nothing by itself: the send goes again at the next tick, and the node closes the order only once `sessionOf`, read at a block at least 8 blocks past the last receipt of the order's own sends, contradicts the call (a start of another task wallet, or a session whose cover is not the call's with no send of the order still out). A `transaction.call` read with no start object of the grammar and no start recorded, and a start refused at its estimate where `sessionOf` holds no start and `orderTerminatedAt` is not 0, read the same way, close the order too. Every own closing carries the cover `sessionOf` answers and goes only while the order is PROCESSING: on an order an expiry ended nothing is sent. Every other object the agent reads from an integration test's bucket is read the same way, its size first and its body in pieces, up to a bound of its own on every network, each at least the widest the released trustedzones write: `context_test.etny` 128 bytes, `capability.etny` 4,096 and `capability.time.etny` 1,024; one past its bound, and one of the last two that is not read, is taken as one not written.

A backstop's re-run of an integration test that the order's deadline ends, or does not let begin, leaves the test's failure count and its retry time as they stood.

## The object store

The enclaves of a run and the agent hand each other their objects through a
MinIO container of the node's own, `etny-swift-stream`, which
`node/docker/docker-compose-swift-stream.yml` describes and which listens on
the node's loopback address and on the `ethernity` network of its containers.
Its root is the agent's alone. The agent draws the root's login once, the
access key `ecldroot` and 12 hex digits, the secret 40 hex digits, and keeps it
in `~/opt/etny/store-root.json` of its own user (mode 0600, its directory made
with mode 0700 where it does not stand); a file there of another form is
replaced, which one line says. A process reads the file once, and the root it
read or drew is its own to its end: at each start of the store and before the
users of a run are made, a file that is gone, damaged or holds another root is
written back with the process's, which one line says, so that the agent started
again while a run stands is answered by the container that run keeps. The compose holds no login: it takes the two
values and the form of its container from `ECLD_STORE_ROOT_USER`,
`ECLD_STORE_ROOT_PASSWORD` and `ECLD_STORE_FORM`, which have no default and
which the agent sets in the environment of that one compose run alone, so
docker-compose refuses a run of the file by hand before it makes anything. The
store ends an upload in parts that was begun and never ended once it is two
hours old, at a turn it makes every hour, the first six hours after its start.

The agent brings the container up at its start and at the construction of each
network's handle while no run's enclaves stand, in the start of an order, of an
integration test and of a probe before their enclaves, and at the start of each
try of a hold of the store; one start of the store at a time runs in the
process, and no enclave of a run stands under it (`node/swift_stream_service.py`,
`object_store_up`). Each looks at the containers of the store first. One that
carries another form than the agent's in its label `cloud.ethernity.store.form`,
or none, is stopped, removed and made anew on its data (`The object store's
container etny-swift-stream stands in another form than this agent's: it is
stopped and removed, and made anew on its data`): the form is a keyed hash of
the compose file and the root's login, so a changed file or another root gives
another. A container `<12 hex digits>_etny-swift-stream`, which docker-compose
of the first generation leaves of an `up` that failed, is removed. Then
`docker-compose up -d` runs, and the root's list of users is asked for each
second for at most 60 s; where no answer came, one line says what the last try
met (`The object store did not answer its root within 60 s; the last try met
...`: no connection, no answer, a refusal of the root, or another status), and
what follows decides: an order's preparation goes on to its start's deadline,
and a handle whose root call the store does not answer within 300 s, the
container started again meanwhile, is built again. The data directory,
`node/docker/etny-swift-stream-data`, is never removed. The first start of a
process also removes every user of the store.

The agent takes an answer of the store as one only where it is right and whole
(`node/swift_stream_service.py`). An answer of status 499, or of 500 and above,
is none, with a body or without; nor is a stat or a get of an object whose
answer carries no `ETag`, a body of another length than its own answer names,
or a listing whose body is none: such a read says nothing of the object, neither
that it is there nor that it is not, and is made again. A put whose answer
carries no `ETag` is made again within its call's bound, a put in parts from its
beginning; where a call has no bound of its own, twice, and its caller is told
that the object was not put. A bucket's creation and its removal are read back
and made again in the same way where the bucket does not stand after the one or
still stands after the other. Where no connection was had, and where the store
did not answer, the agent runs `docker start etny-swift-stream`, waits for the
root's answer and makes the call again, at most three times a call. A store that
refuses the root (status 403) is not started for it: it is said to stand under
another root.

Each enclave that uses the store has a user of its own there, made for its run
alone: the trustedzone and the securelock of an order on the order's bucket,
the trustedzone of an integration test and of a probe on
`etny-bucket-integration`. The user's policy lets it read that bucket and put
the objects its enclave writes there, and nothing else of the store
(`node/store_access.py`). The users are made in each try of an environment's
start, once the images are in place and before the first enclave starts: every
earlier user of the store and every earlier file is removed; the run's policies
and users are made, and the store's lists of both are read once and hold each
user, enabled and with its own policy; the credential of each is written as
`/run/ecld-store/<service>/store.json`; and each object the agent put into the
bucket for the run is asked for and held to the size put. The run's compose
mounts that directory of the service read-only at `/run/ecld` of its container,
and of no other one.

An agent that runs as root makes `/run/ecld-store` itself (the directories mode
0700, the files 0400). The repository's unit
(`ubuntu/etc/systemd/system/etny-node.service`) runs the agent as root and needs
none of the lines below. An agent of another user gives the services'
directories mode 0755 and the files 0444, under a `/run/ecld-store` of its own
with mode 0700; it cannot make that one in root's `/run`, and its systemd unit
gives it with these three lines, which stand in a drop-in of the unit (a file
`/etc/systemd/system/etny-node.service.d/<name>.conf`, read after `systemctl
daemon-reload`) before the agent's first start of this line:

```
[Service]
RuntimeDirectory=ecld-store
RuntimeDirectoryMode=0700
RuntimeDirectoryPreserve=yes
```

Without them each making of the users fails, its line naming the three, and the
node takes no order. A stop of the service leaves the files under the
repository's unit and under a unit with the third line; under a unit with the
first line and not the third they are removed at each stop. No file outlives a
reboot of the host.

A step of the users that fails is said (`The object store's users of the
<run>'s enclaves were not made: ...`, naming the call or the file and no value
of a login) and ends the try: an order's start is tried once more, an
integration test's and a probe's is not. Where a start ends so (an order with
`Order <id>: Task execution failed, the object store's users of its enclaves
were not made`), or at its deadline in a call the store did not take, no order
is placed or approved on any network (`The object
store's users of the enclaves were not made (...); no order is placed or
approved until a try between orders makes them, every 300 s`) until a try made
between orders, under the task slot, passes: the store brought up, the user and
the file of an integration test made and both removed, within 120 s. Before
each such try, and each of a bucket's preparation or an environment's removal
that holds the orders back, the node's orders on every network of the process
are read: it is made where none is live, and put off while those of a network
are not read, which one line says (`The orders of the node on <network> were
not read: what holds the node's orders back is not tried again until the orders
of every network were read`). No
preparation of a bucket and no start of an environment ends that hold, and each
try past the third that does not is logged as an error.

Every user of the store and every file of one are removed again once a run's
containers are (`The object store's users are removed: <n> users, <m>
policies`), at the first start of a process that took up no run with its
containers, and before a start makes any. Where the store does not answer the
removal after a run, one line says so (`The object store's users were not
removed with the enclave environment (...); the next start removes them before
it makes any`).

A run that the agent, started again, takes up keeps its users and their files.
It is taken up only where its `docker-compose.yml` mounts those files, and each
of them stands or its run file holds `transaction.call` or the result, after
which its enclaves need none. A run that is not taken up for
them is said (`its run file stands and the object store's file of
etny-trustedzone and etny-securelock does not stand: its run is not taken up and
its enclaves are removed`); its order goes on as any whose trustedzone does not
run (section "An order's run").

### From the 3.8 line to this one, and back

A node is moved while no order runs on it. Here:

1. `NETWORK` of the operator's `config` names a network of this line (section
   "Networks and platforms"). The file the agent reads is the VM's,
   `/home/vagrant/etny/node/config`; the host's `mvp-pox-node/config`, which was
   copied there as the VM was made, is changed with it. A name of the 3.8 line's
   is passed over with one line, and an agent left with no network ends.
2. For an agent that is not root, the three lines above stand in a drop-in of
   its unit.
3. The two settings of the VM's checkout take this line's branch (section
   "Another branch on a test machine").
4. `sudo systemctl restart etny-node`. This start makes the store's container
   anew, under the new root and on the same data.

A request the 3.8 line left open stays on its own PoX: an order placed on it
there is not run by this line.

Back:

1. `sudo ./etny-node.py --leave --network <name>`, from `node/`, for each
   network the node serves, and again until its answer says `it holds no
   offer`. It comes first because an order placed on an offer that still stands
   is not run by the 3.8 line. The answer says so only once no acceptance of a
   hand-over stands either: while one does, it names the order, the block its
   successor falls due at and the one the window ends with, each with its
   time, and the node serves that successor to its end.
2. Where the bond or the ledger balance is wanted back: both stay in the PoX
   2.0 otherwise, and the 3.8 line has no command for either (section "PoX 2.0
   matching"). `--withdraw` alone takes the ledger balance. For the bond
   `<NETWORK>_POST_BOND=false` is written into `config` first, which keeps a
   start of the service before step 3 from posting it again; then `--unbond`,
   and `--withdraw` from the time its answer names on, until which the agent
   runs on.
3. `sudo systemctl stop etny-node`.
4. `sudo docker rm -f etny-swift-stream`, where `docker-compose version --short`
   begins with 1: that docker-compose does not make a container anew on a
   current docker. The data directory stays, and the users made for the enclaves
   stay in it until the node runs this line again.
5. `NETWORK` of the VM's `/home/vagrant/etny/node/config`, and of the host's
   `mvp-pox-node/config` with it, names the networks of the 3.8 line again, and
   the two settings of the checkout are those of a clone (section "Another
   branch on a test machine").
6. `sudo systemctl start etny-node`.

## Fetches from IPFS

Each fetch says whether it expects a file or a directory: the image tree is a directory; the compose, the challenge, the code and the input are files. Kubo is asked first (for the challenge, the code and the input the gateway beside it from the 10th second on, above), with its plain `get` (a tar with no compression), and with no other call of `get`; the gateway is asked for the tar archive (`?format=tar`) of a file as of a directory, with no content coding (`Accept-Encoding: identity`), its raw bytes written, and no page of it is read; an answer of the media type `inode/symlink` (a Kubo gateway's answer to the plain URL of a UnixFS symbolic link) is content the node refuses before any byte of its body is read, and the `?format=tar` answer the agent asks for such a link (`application/x-tar` with one symbolic link member) is refused by the unpacking. A cached CID is fetched again where its entry is not the file or the directory asked; the CIDv0 of a file longer than 262,144 bytes is fetched again at each order.

The agent unpacks a tar itself, reading it as a plain tar archive and no other format: the first end-of-archive block ends the reading, and the answer is whole only where one follows the last member and the bytes between each file's data and its 512-byte boundary are all zero. It takes members only of the regular-file type (no contiguous or sparse file) and directories, below the CID by plain segments, each below the CID's directory or a directory an earlier member named, so that it makes no directory no member names: at most 139 segments and 579 bytes a path below the CID (the deepest path of a docker registry's layout), 255 bytes a segment (the longest name ext4 takes) and 65,536 members an archive, each name once, a directory excepted, which may be named again; a member whose creation fails for its own name or kind (a name too long, an entry that exists, a path component that is no directory or is a directory, too many levels of symbolic links) refuses the archive. Where a file is asked, the archive is one regular member named by the CID; where a directory is asked, its first member is named by the CID. Content of the other kind than the one asked, and an archive that holds a link, a device or any other member, is refused whole at the member that shows it, on Kubo's road and the gateway's alike: the refusal is logged once with the CID and its reason, the fetch makes no further attempt and fetches nothing after it, the pin the fetch made is released as below, and the run of an order whose tree or file is refused ends with `Refusing order <id>: its <field> names content the node refuses`, the field whose fetch was refused; an answer of the gateway for a challenge, a code or an input that is refused so is not used and the gateway is asked again (section "An order's run").

A `get` of Kubo that ends in a connection error or a time-out (no connection within `IPFS_TIMEOUT`, no response within it, a read of the body that waits longer once the response began, or the text of an error status not read) closes its connection and then probes the daemon with `version`, with a time-out of 10 s for the connection and for each read. Where the daemon answers, the `get` gave a broken answer. A `get` of a tree or of a compose that timed out after it was sent (a time-out of the connection is taken as a connection error) is not asked of Kubo again in that fetch: the gateway is asked for the CID once, with one try, and where it does not serve it the fetch ends with no further attempt; a `get` of a challenge, a code or an input is a failed try, asked again until the order's deadline (section "An order's run"). A local daemon that does not answer is restarted, at most once a minute by a monotonic clock, with the drain of the pending pins and a garbage collection once it answers again (a reconnect within the minute drains and collects nothing), and the gateway is asked; the `systemctl restart ipfs` process is ended after 180 s, which ends systemctl and not the unit's job in systemd, and after such an end the next restart reads the unit's `ActiveState` first and issues no command while it is `activating`, `deactivating` or `reloading` or is not read; a thread waits at most 190 s for another's restart, and no call to Kubo's API is made while a restart is decided. The construction's `systemctl start` and `stop` of ipfs are ended after 180 s too, and a handle waits at most 190 s for another's version check. A garbage collection of the agent (the cleanup's, the one after a restart) is skipped while a registered-image attempt runs or a gateway fetch's add has not yet asked its pin, and a timer closes its request 600 s after it began; the close waits for a read under way, which ends at its own time-out (`IPFS_TIMEOUT`). The replication-only agent's hourly collection, made under the registered-image lock, is the same call (held off while such an add has not asked its pin, and closed by the same timer); its hour counts from a collection that answered to its end, and one held off, ended or failed is asked again at the next registered-image attempt.

An answer that is no whole archive of the kind asked (an error status of Kubo's `get`, a body that is empty, cut, followed by other bytes, holding other bytes than zero between a file's data and its block boundary, whose first member is not named by the CID, or that is not read as a plain tar archive, and a gateway's answer that states a content coding) is a failed attempt: the gateway may still be asked. A pin is the fetch's own where Kubo answered pin/ls that the CID was not pinned before the pin was made. It is released when the fetch ends without the content, whatever the reason, by the last holder of the CID in the process to end (a fetch, a replication road, a pin of the spool of pending pins), and stays where the pin cache of any network of the process names the CID; a pin that stood stays; a fetch of the CID that begins while its release runs waits for the release's end. The process has one IPFS connect URL (`IPFS_CONNECT_URL`) for every network, so one Kubo; another agent process on the same Kubo keeps its own holders and pin caches. An empty `IPFS_GATEWAY_URL` is no gateway. An answer the node's disk does not take (no space, no inode, an I/O error) ends the fetch of a tree or a compose at once: no restart, no gateway, no further attempt; of a challenge, a code or an input it is a failed try.

Everything a fetch writes, the answer and what is made of it, stands in one staging directory beside the destination (`<cid>.<random>.unpacking`), the whole answer written before it is read, each file and, on Linux, each directory synced before the result is renamed in. An image tree stays named in the agent's file of extracted trees through a replacement of its directory, which is moved aside to `<cid>.<random>.removing`, renamed back where the replacement fails, and removed; the image tree pass forgets a named tree whose directory is absent. The leftover pass of the cleanup removes, once they are an hour old and whatever `IPFS_PIN_RETENTION_DAYS` and `IMAGE_TREE_RETENTION_DAYS` say, the `<cid>.<random>.removing` and `<cid>.<random>.unpacking` entries, the released agent's answer files `<cid>.tar.gz` and `temp_<cid>.tar`, and the `.writing` files a stopped write leaves. What the agent adds to Kubo after a gateway fetch is read from disk while it is sent, one file at a time, and added unpinned (`pin=false`); the fetched CID is recorded first and pinned once the add answered, the one CID the agent pins and records.

The pin cache, `node/<network>/ipfs_cache.txt`, names the CIDs the agent pinned or fetched, each in canonical text: one object for every thread of a network, whose lock no thread holds while the file is written. The file is written whole, beside itself and moved over it: a change outside a batch asks for a write at once, and the changes of one cleanup pass, or of one replication round, the mirror's with its cleanup, ask for one at its end, an earlier write another thread asks for carrying them sooner; a change inside a batch asks for no write, and adds none to the writing of another thread. It is synced at most once every 60 s (`PIN_CACHE_SYNC_SECONDS`, a chosen value), whatever the number of writes; a write moved without a sync rests on ext4's rule for a rename over a file under its default `data=ordered` and `auto_da_alloc` (the earlier whole write or the new one after a loss of power), and a stop of the process leaves the file as its last write. A load drops every key that is no CID in canonical text and reads a timestamp that is no finite number, 0 or less, or later than the load as the load's time; a file that does not parse (no JSON, no UTF-8, arrays and objects nested deeper than 32 levels) is kept as `ipfs_cache.txt.<nanoseconds>.unreadable` and the cache starts empty, and where it cannot be renamed, or its read raises an error of the disk, nothing is written over it. An image tree's manifests, an integration test's capability time statements, the pin cache's file, a CAS's REST answer and ipinfo.io's answer are read through `node/json_bound.py`, which refuses a text whose arrays and objects nest deeper than 32 levels, found by a scan of the text before it is parsed, with the refusal each reader gives a text that is no JSON. The scan reads one character of the text a step and holds a fixed amount of memory whatever the text. Each of those texts but the pin cache's file reaches the reader bounded in bytes: a manifest at most 1 MiB, the time statements 1,024 bytes, a CAS's answer 65,536 bytes read within the resolver's probe time-out (`CAS_RESOLVER_PROBE_TIMEOUT`, 10 s) and ipinfo.io's 16,384 bytes within 10 s, each answer read in pieces and ended once it passes its bytes or its time, and handed to the reader as the bytes that came, by no charset a header names. The replication (section "Mirror mode") pins and records a CID only in canonical text; an ESR record whose CID is none is set aside with one log line. The current states of the network's Enclave State Registry are a table of `node/<network>/esr_progress.json` (`current_states`: of each enclave and key the CID and the version of its latest commit and the block of that commit's log), which each scan of the replication writes from the registry's `StateCommitted` logs before it moves the block it has read to, and which the cleanup reads. The RPC's replicas may stand at different blocks, and the chain may take a commit back: a scan begins 8 blocks below the block the one before it read to, and reads again each entry whose block is not below its first one. Where `getState` answers a version below the newest known of a key, the key's entry stands while the scan's head is at most 8 blocks above that version's block; past that the state is read once more at the head by its number, and what it answers is taken. A key that was not read stands by name beside the table (`states_unread`), and the next scan reads those keys and the ones its own logs name; a range of the logs that was not read is read again with all that follows it. So a state the registry names is kept whatever its entry's age, and a superseded one, or a session body that is the latest no more, ages out after the retention. The table names the registry it was read from (`states_registry`): where the network's registry is at another address, or the table names none, it is taken out and the registry scanned anew from `ESR_SCAN_LOOKBACK_BLOCKS` back, and what it kept pinned ages out after the retention. The time of the last scan that read every range and every key of it stands beside the table (`states_scanned_at`): where it is older than `IPFS_CLEANUP_INTERVAL_MINUTES`, or no table stands, the cleanup scans the registry itself first. It begins no read of that scan later than 300 s after the scan began, its wait for a scan of the replication's among them, and a read under way then ends at its own time-out and tries (`The scan of the network's current states ended before it was whole (<why>); the next one reads what it did not`). Where that scan is not whole the cleanup unpins nothing and removes no file a CID names but the image trees (`The current states of this network's registry are not read: this pass removes no pin and, the image trees aside, no file a CID names`), and makes its collection; the mirror's cleanup is not made then. A cleanup that has to scan gives way to an order of the node on the network, and to the successor of a hand-over the node accepted that falls due before the scan and the collection could both have ended (1,050 s). It does not begin while one of them stands (`The IPFS clean-up waits: <why>`), and ends where one comes during the scan (`The IPFS clean-up ends at its scan of the registry (<why>): it removes no pin and asks no collection, and the next idle pass makes it`); Kubo's collection is not made in such a pass of the loop, nor one the free disk or a removed image tree asked for, and the cleanup is made in the loop's first pass after it. Kubo keeps one pin of a CID for every network of the process and every road that asked it: no road takes a pin another record holds (another network's pin cache, a current state, a registered image, an upload of the intake within its time), its own entry alone leaves, and where one of those records is not read nothing is unpinned and the entry stays for the next pass. A pin asked with no IPFS connection is not recorded as made; a replication round whose IPFS connection is missing connects again first, asking no restart, and one that stays without a connection asks Kubo nothing and says so in one line. A pin of the spool of pending pins (`node/<network>/pending_pins/`, drained at a restart of the daemon) is recorded once Kubo stored and pinned it, and its spool is removed only once a write of the file that holds the record has ended; an add that answers another CID than the bytes give has that CID's pin removed, unless a pin cache or a holder of the process names it. The replication and these pins hold their CID among the agent's fetches while they pin and record it, so a fetch of the same CID that ends without the content leaves them the pin; a holder that begins while a release of its CID runs waits for the release's end. A cleanup pass connects a Storage marked not connected once, asking no restart, and a hash to keep whose pin raises is logged and the pass goes on. The cleanup (at most once per `IPFS_CLEANUP_INTERVAL_MINUTES`) unpins an entry older than `IPFS_PIN_RETENTION_DAYS` and, once Kubo answered the unpin, removes the entry and the file or directory its CID names directly under `node/<network>/` and directly under `node/`, whatever its name begins with, an image tree excepted, which its own pass removes; an entry whose unpin was not asked stays for the next pass. The cleanup also removes, unpinning nothing, a file or directory directly under `node/<network>/` named by a CID that the cache does not name, that is no image tree and not kept, once its own modification time is older than `IPFS_PIN_RETENTION_DAYS`. The image tree pass and the leftover pass read `node/` as they read `node/<network>/` and remove there exactly the same names: an image tree is a directory named by a CID in canonical text that holds a docker registry's layout (one of another name is left, and said once, but for the leftover pass's own `<cid>.<random>.removing` and `.unpacking`), the keep set under `node/` is the network's own, and the leftover pass also removes `ipfs_cache.txt.<nanoseconds>.unreadable` once it is more than 30 days old and a newer one exists, counting only a name whose 19 digits are a time not later than the pass.

## DO request age

A DO request created more than `DO_REQUEST_MAX_AGE_SECONDS` (86400) before
the timestamp of the chain's newest block is not within the agent's age
rule (`placement.within_age`, by the request's `createdAt` of
`getDORequestStamp`); `<NETWORK>_DO_REQUEST_MAX_AGE_SECONDS`
or the argument `--<network>_do_request_max_age_seconds` sets one network's.
The placement's pass (section "The placement") reads the requests from the
newest down to the first one past it.

## The 2.0 PoX

At start, before anything else is read or sent, a handle binds its
network's PoX (`node/pox20.py`): only where `CONTRACT_ADDRESS` is set, the
address holds code and `VERSION()` answers `"2.0"`, and the PoX names its
matching contract (`matchingAddress`), its pricing (`pricingAddress`), its
reader (`readerAddress`), its reservation broker
(`reservationBrokerAddress`), its token (`erc20Address`) and its approvals
contract (`approvalsAddress`), none of them the zero address but the broker
(a PoX without reserved orders). The handle logs `Protocol contract
<address>: VERSION() 2.0` with the six addresses. Every other answer (no
address, no code, another word, a call that reverts or does not decode, a
zero address) is logged once, `The PoX at <address> ...; nothing is sent on
this network, and its PoX is read again every 10 minutes`, and nothing is
sent on the network; the other networks go on. A read the RPC does not
answer is made again up to ten times, three seconds apart. The pricing's
`params()` is read by its fields' names.

A handle that is not the mirror's then tests the network's chain against
its `BLOCK_NUMBERS` at the newest header: on `own` the header carries no
`l1BlockNumber`; on `parent` the parent chain's number of the newest block
(the header's `l1BlockNumber`, or `blockL1Num` at
`0x00000000000000000000000000000000000000C8`) is answered and is not the
block's own. A chain that fails the test, and every network of `parent`
(the LiteForge pair), is logged once in the same line, `The PoX at
<address> stands on a chain ...`, and nothing is sent on it. On the other
networks the agent reads the PoX through `node/pox_client.py`: each read at
a block it names, each answer by the ABI's names, and a DO request's
strings, which stand in one `DORequestData` event alone, from the block its
`getDORequestStamp` names, by one `eth_getLogs` over that block, read again
where the RPC answers no such log, two, or that it cannot find the block;
the run of an order reads its request's strings so. A request's strings, a
reservation template's or a result of which one is no UTF-8 text are taken as
strings that are refused, at the first read and with no byte of them
replaced: the request is out for good (`its metadata2 is no UTF-8 text`), an
order of it ends with a refusal, the announcement of a hand-over on such a
template is dropped, an upload to such a request without a signature is
answered as one of a CID it does not name, and the result names no file. The
ABI files under
`node/` are those of the release's contracts.

The node stands on the PoX as section "PoX 2.0 matching" states. Its capability record comes from the
trustedzone's integration test, which waits `INTEGRATION_TEST_SECONDS`
(900 s): the test writes `capability.time.etny` and `capability.etny`, the
agent admits the record (`record admitted` in the log) at cuv 4
(`CU_VERSION_MIN`) and above with `gflops` at most `CU_MAX_GFLOPS` (6,400),
and keeps it in `node/<network>/capability.json` for seven days, re-measuring
72 hours before; a stored record below cuv 4 or without `gflops` is dropped when
the store loads, and its integration test runs again. An entry of a pass says
that the test's enclaves ran with users of the object store (`store_user`); one
that does not is dropped with its record when the store loads, and its
trustedzone is run by the node once its test, which runs again, passed (logged
as `Integration test of <name>: its stored pass does not say ...`). A test that passes and
admits no record where one is expected of it (a trustedzone that requires
dcap, on a network with a validator set: the read of its validator's seat gave
no answer, its line names no validator, or one of the two objects was not read
whole) keeps the record that stands, and runs again 10 minutes later, then
after a wait that doubles to 6 hours at most, until one is admitted.

Settings of a network for the broker (every one optional, read as the
section "Configuration" says):

- `<NETWORK>_FARM_INVITE` (empty): a farm owner's invitation
  `<farm>:<expiresAt>:<signature>`, joined with `joinFarm` asked of the
  wallet's queue (its estimate and a quarter, the network's price) and
  looked at in the idle loop; a join out is looked at again, and one the
  broker refused at its estimate or reverted is logged once and recorded,
  and the node stays farmless until a fresh invitation.
- `<NETWORK>_ACCEPT_RESERVED` (false): the offer accepts reserved orders and
  the node keeps its commitment to them (section "Configuration").
- `<NETWORK>_FARM_ACCEPT` (false): the node accepts hand-overs of reserved
  orders (section "PoX 2.0 matching"), where `<NETWORK>_ACCEPT_RESERVED` is
  true and the PoX names a broker: those announced to its farm, and those
  that appoint it announced by a node `<NETWORK>_APPOINT_ACCEPT` names.
- `<NETWORK>_APPOINT_ACCEPT` (empty): the announcing nodes whose appointment
  of the node it accepts, their addresses, each 0x and 40 hex digits in
  either case, separated by commas (white space about an entry and an empty
  entry passed over); a value with an entry of another form names no node
  and is said once at ERROR, without the value; the agent reads it at its
  start.
- `<NETWORK>_LOGS_CHUNK_BLOCKS` (9000; 3000 on `litvm_liteforge_pox20` and
  `litvm_liteforge_unsafe_pox20`): the blocks one `eth_getLogs` call reads,
  at most what the network's RPC serves in one call.

The farm's join runs only on a network whose PoX names a broker
(`reservationBrokerAddress` not the zero address). The node runs the
reserved orders the broker places on an offer that accepts them
(`<NETWORK>_ACCEPT_RESERVED`), stages their replays and hands over in an
order's own window (section "An order's run"); it announces a hand-over on
the operator's `--handover` alone and accepts one where
`<NETWORK>_FARM_ACCEPT` is true (section "PoX 2.0 matching"). The systemd unit
sends SIGHUP on a stop (`KillSignal=SIGHUP`), on which the agent writes
the file of the order's run once its tick in progress is over (at most
120 s) and the files of its queues, and ends; the order's containers and
its bucket stay, and the next start takes the order up while its
trustedzone runs or once its end is written (section "An order's run"). A
SIGTERM ends the agent with no write, and the next start takes the order
up the same way. `ubuntu/etny-node-start.sh` installs the repository's unit
whenever it differs from the installed one.

## The wallet's sends

Every transaction the agent sends goes through the queue of its chain and
wallet (`node/sends.py`), one in the process, which the handles of the
chain's networks share (the bloxberg testnet pair shares one). A caller
asks for a send by a key of its own and is answered at once: waiting, out,
mined, reverted, refused at its estimate (nothing sent), lost (another
transaction of the wallet took its nonce) or cancelled (below); it looks again at its next tick
and never waits for a receipt.

- The nonce is the higher of the wallet's count and the last one signed
  plus one. A send's newest bytes are handed to the RPC again every 30 s
  while the count has not passed their nonce; its receipt decides, else
  the count and what the chain holds at one block; a read that fails
  decides nothing. A mined send is held until the head is
  `RPC_REPLICA_LAG_BLOCKS` (8) blocks past it.
- Its gas limit: a start's, a row's and a result's the larger of the newest
  gas table's figure and the estimate, a heartbeat's its estimate and
  `BEAT_GAS_ALLOWANCE` while late claims are pending, any other the
  estimate and a quarter.
- A start, a row or a result whose estimate the PoX refuses ends refused,
  nothing sent, but where the send of its order it follows (a row the row
  before it or the start, the result the last row its cover counts) stands
  in the queue before it, waiting, out or mined, to the same contract: then
  it goes at the gas table's figure. Any other send whose estimate is
  refused waits while a send is out. An order's start, row, result or
  closing that ended refused or reverted is asked again at most twice
  (`SENDS_OF_ONE_MAX`, 3), the ends counted in the order's `run.json`; once
  the order's sends ended so 8 times (`ORDER_ENDS_MAX`), or one row's 3
  times, no further row of it is sent and its result goes without them.
- Its price: the network's (on an EIP-1559 network the latest base fee and
  a tenth plus `MAX_PRIORITY_FEE_PER_GAS`; a price above `MAX_FEE_PER_GAS`
  makes the send wait), an order's capped fee where its caller gives one. A
  start, a row, a result and a heartbeat in the last quarter of its slot
  start at the full-block price; a send still out after two full blocks, of
  the newest 64 a pass reads, is
  signed again at its nonce at twice its price, up to `MAX_FEE_PER_GAS`
  (128,000,000 wei on the bloxberg testnet pair, 64 times its price; 0
  bounds no price and raises nothing). A send with an order's capped fee
  starts at that fee and is raised by neither: only its caller moves it to
  another price. On an EIP-1559 network a send out at the network's price
  (none of an order's capped fee) is signed again at its nonce at the first
  pass whose base fee and `MAX_PRIORITY_FEE_PER_GAS` stand above the max fee
  of its newest bytes: at the network's price then, each fee field at least
  a tenth above the newest bytes', nothing where that stands above
  `MAX_FEE_PER_GAS` (the next pass looks again); its two full blocks count
  on from where they did. Whichever of a send's bytes is mined ends it, and
  `node/sends_<chain id>.json` holds each of them.
- An order's start, rows, result and closing go at its capped fee, and none
  of them is asked while its gas wait holds. One that is out at that fee
  when the base fee passes the cap is taken off its nonce (below), which
  every later send of the wallet waits behind, a heartbeat among them, and
  is asked again once the wait is over; a key whose sends were cancelled
  three times in one order (`cancels` in its `run.json`) is left out at its
  cap. From the wait's end on, the order's end or 120 s before it for a
  session, or its termination (`orderTerminatedAt`) where that is earlier,
  the rows and the result take the network's price, up to
  `MAX_FEE_PER_GAS`, those out signed again at it; the start and the node's
  own closing, whose wait has no end, keep the cap. Once the chain holds the
  order `CLOSED` or `CANCELED`, the PoX takes none of them: those waiting
  leave the queue and those out at the capped fee are taken off their nonces
  once the base fee stands above it, in the process that ran the order or
  in the next one.
- A send that is out and can no longer go is taken off its nonce on its
  caller's word (`Sends.cancel`; a missed window's notice and fail, an
  order's capped sends): the
  queue signs at that nonce a transfer of 0 from the wallet to itself, its
  gas limit its estimate (21,000 for a wallet), at the network's price and
  each fee field at least a tenth above the bytes out, nothing where that
  stands above `MAX_FEE_PER_GAS` (the next pass looks again), and signs it
  again behind a base fee that passes it. The transfer mined ends the send
  cancelled, and its key may be asked again; the send's own bytes mined
  first end it as any send. The queue's file keeps the transfer's bytes
  apart from the send's, so an agent started again goes on with it.
- At most eight sends are out, their gas limits together at most half the
  newest block's; they go in this order: a heartbeat in the last quarter of
  its slot, the starts, rows and results, a heartbeat, the rest.
- The log names each send once when it is handed, once at its end and once
  a minute between.
- The sends out and mined stand in `node/sends_<chain id>.json`, written
  before a send's bytes are first handed; at the agent's start they are
  taken up before any network is started, and their bytes handed again. The
  file keeps each send's calldata and the fee fields its caller gave it: a
  send taken up is signed again at its nonce by the rules above though no
  caller asks its key, but for one with an order's capped fee, which is
  priced by it alone until its caller asks. A caller that asks for its key
  again is answered by the send taken up; one no caller asks for is settled
  by its receipt, else lost 8 blocks after the wallet's count passed its
  nonce.

## PoX 2.0 matching

A network's matching contract is the one its PoX names (`matchingAddress`);
the agent ticks the node's standing there as below.

- The node's standing (`node/standing.py`) takes one step at a time, each
  decided on the node's state read at one block at or past the block of
  its last send mined, and the next once the chain shows the one before:
  while no parameter set is in force, the bond and the record alone; under
  a ban the AVAILABLE offer is cancelled and nothing else is sent until its
  end; the bond of one offer (`endTerms`' `bondPerOffer`), the token's
  `approve` of the PoX for exactly what the ledger balance does not cover,
  then `bond` (a line every 10 minutes says what lacks where the wallet's
  tokens do not cover it); after a draw a top-up of at most one offer's
  bond, one in 7 days unless an order placed since the last one was paid
  (`settlementOutcome` 1), and past that one line and the AVAILABLE offer
  taken back; the record (section "The 2.0 PoX"); the node's rewards wallet
  (below); one offer,
  `addDPRequestV2` with the record's word (the cores, memory, storage and
  bandwidth each at most 255), the tip, the templates of the node's
  trustedzones that PoxMatching registers and the flag of reserved orders
  `ACCEPT_RESERVED` gives (section "Configuration"), a second
  AVAILABLE offer cancelled; the record's renewal from 72 hours before its
  end, and at once after a change of the bandwidth, `ENCLAVE_MEMORY_GIB` or
  `EPC_MIB`, with no order and no test running: `setRecord` alone where the
  word the node states covers the offer, else the offer cancelled, the
  record set, the offer added and announced, each once the chain shows the
  one before (a BOOKED offer after its order); free memory or disk replaces
  no offer; an offer whose templates are not those PoxMatching registers
  of the node's trustedzones (read every hour) is cancelled, added and
  announced again, once the integration tests of the node's start have
  run; and `announce` where no period is open on it,
  after a pause not before `minPauseSeconds`, naming the offer's templates
  whose trustedzones have passed their integration test on the node, and
  not before one of them has (one line says so). An offer the validators
  cancelled is not added again under the same record and templates (one
  line says so); after a drop (`dropNode`) the node posts its bond, adds and
  announces again. `node/<network>/standing.json`, a file of the PoX,
  holds its offer, its adds' count, its bond posts and its cancels, the
  count of its own withdrawals mined, the one asked and not yet ended, and
  a refusal of one kept with the payee and the balance it was decided on,
  the count of its `setPayoutAddress` mined, the one asked and not yet ended,
  and a refusal of one kept with the address it named and the one
  `payoutAddressOf` answered.
  The PoX pays what the node earns to the address it holds for the node when
  an order is settled (`payoutAddressOf`), the node itself until it names
  another. With `<NETWORK>_PAYOUT_ADDRESS` the running agent names that
  wallet, `setPayoutAddress`, once the record stands and the bond is posted or
  waits for the wallet's tokens, before an offer is added, and at its next look
  for a node whose offer stands;
  while the send waits or is out no offer is added. Under a ban, a leave or an
  operator's command it names none.
  **The wallet is named once: from then on the node's key cannot change it,
  the named wallet alone can (`changePayoutAddress`). Name a wallet whose key
  you hold.** A naming that is sent and not yet mined is taken back where the
  setting is changed or emptied and the service started again before it is
  mined (`setPayoutAddress(<wallet>), sent before the agent was started again,
  is taken back: <NETWORK>_PAYOUT_ADDRESS names <the setting's wallet | no
  wallet>. ...`): a transfer of 0 from the node to itself takes its nonce, and
  the node then goes on with the setting as it is. One mined is not taken
  back, one mined before that transfer among them. Where the PoX holds another
  wallet than the setting's, the node
  sends nothing and one line says so: `The PoX pays what the node earns to
  <named>, not to the wallet <wallet> of <NETWORK>_PAYOUT_ADDRESS: the change
  is the transaction changePayoutAddress(<node>, <wallet>) of <named>; the
  node sends nothing for it`. While a farm's join of the PoX's broker is
  stored for the node (`farmJoinOf`) its farm is paid, and nothing is sent or
  said. A join that a broker the PoX names no more reported is undone, with
  and without the setting: by the node's `setPayoutAddress` of the setting's
  wallet, else of the node itself, where the join stored no other wallet, and
  by the `changePayoutAddress` of the wallet it stored, which one line names,
  otherwise; `farmJoinOf` is read for this at the standing's first look (at a
  start of the agent, and at each daily restart). A `setPayoutAddress`
  refused at its estimate or reverted is said once and not asked again until
  the setting changes or `payoutAddressOf` has answered another address, the
  farm's while the node is in one among them, and the offer is added
  all the same. None is asked while the node's `joinFarm` waits, is out or is
  mined less than 8 blocks below the head, and no `joinFarm` while a
  `setPayoutAddress` is. The ledger balance the node holds from before the
  naming stays the node's: `--withdraw` pays it, and `WITHDRAW_ABOVE_WEI`
  watches the named wallet's.
  The operator's commands, `etny-node.py` with `--leave`, `--handover`,
  `--withdraw` or `--unbond`, are run as root, from `node/` of the agent's
  checkout in the VM: `sudo ./etny-node.py --leave --network <name>`.
  `etny-node.py --leave --network <name>` drains the node on that network
  for maintenance: it writes `node/<network>/leave.json`, which the running
  agent answers at its standing's next look, and prints the answer within
  180 s. From then until the agent ends (the daily restart does not end
  it; a start of the service does) the node takes no order there, its
  AVAILABLE offer is cancelled, a BOOKED one once its order ends (paused
  before where others place on it), its heartbeats go on while an offer
  stands, and nothing else is sent; its bond stays posted. While the node's
  acceptance of a hand-over stands (`node/<network>/acceptance.json`, below)
  the leave is made once it ended: inside its claim the acceptance is
  withdrawn, and the offer cancelled once that withdrawal is mined; past the
  claim, or where the broker refused the withdrawal, the offer stays,
  unlisted, one is added where none stands, and the bond, the record and the
  commitment are kept, until the successor is placed, whose order is served to
  its end, or the window has passed. The leave's answer then names the
  acceptance, the successor's due block and the window's `toBlock` with the
  time each is projected to, and which of the two stands; `--leave` asked
  again answers what stands then. Taken in the run
  of a reserved order, the leave asks nothing of a broker and pays no
  deposit: the order is served to its end, and the leave's answer says so
  and that `--handover` hands it over sooner, at the deposit the node's
  wallet pays the broker and, for a node of no farm, the open hand-over's
  suspension and exclusion (below).
  `etny-node.py --handover --network <name> [--appoint <node>]` announces a
  hand-over window of the reserved order the node runs on its
  reservation's broker, the order's data owner, the appointee 0x and 40 hex
  digits (another text ends the command with code 2 and writes no
  request): it writes `node/<network>/handover.json`, which the running
  agent takes in the order's run once a minute (while the node idles it
  answers that no reserved order runs), and prints the answer within
  900 s. Of the data owner it reads `orderReservation`, `reservationOf`,
  `templateOf`, `orderEndSlot`, `commitmentOf`, `params`, `farmOf` and, for
  a node of a farm, `farmRewardOf` of its farm, of the token `allowance`
  and `balanceOf`, of the PoX the order's `resultGasOf`, `orderTerms` and
  `keeperCreditOf(order, 0)`; it sends, each through the
  wallet's queue under a key of the order (`handoverApprove:<order>`,
  `requestHandover:<order>`), written into the request file before it is
  asked, the token's `approve` of the data owner for exactly
  `handoverGasDepositWei` where the allowance is below it, then, once that
  is mined, `requestHandover(order, fromBlock, toBlock, appointee or the
  zero address)` of the window computed at that look's head; one the queue
  still holds waiting at the next look is taken out and asked anew on that
  look's head. A send of the two that the queue holds no more, mined and gone
  from it between two ticks or before the agent was started again, is counted
  mined where the chain holds what it carried at the newest block: the
  allowance, the window recorded on the reservation; the answer then names
  that block as the one the announcement is mined by (`by block <n>`).
  The window is the broker's own centred window
  (`ReservationSlots.centredWindow`) of the first daily slot of the
  template's `handoverTimeOfDay` whose window opens at least
  `handoverNoticeSeconds` ahead of the block that mines the send, as the
  broker counts it, the agent taking that block as the head and a margin of
  blocks, the larger of `RPC_REPLICA_LAG_BLOCKS` (8) and a minute of blocks
  by `blockMillis` (one mined later reverts `notice too short`, which the
  answer says): `fromBlock` the slot's projected block less half of
  `handoverWindowBlocks`, `toBlock` `fromBlock` and `handoverWindowBlocks`.
  The window fits where its slot is below the order's end slot (the
  reservation's end for the term's last order) and its `toBlock`'s
  projected time and `handoverSeconds` are at most the order's end; a later
  slot fits no better, so where it does not fit nothing is announced and
  the order is served to its end. The answer states the window (its
  blocks, their projected times, the slot, the appointee and the deposit)
  and what the deposit pays: the result's share the broker reserves from
  it (`resultGasOf` x the order's `gasPriceCapWei` x its `tokenPerPol` /
  10^18), which the order's booking moves into the reservation's
  allocation where its result lands at or after `fromBlock` and the PoX
  paid for it; the rest, the deposit less the share, from which the broker
  credits, each at most what is left of it, the sends of the node's own
  window: the placement of its successor (at most `keeperCreditOf(order,
  0)`, the credit before the broker divides it by the gas level of the
  order's template version), the failure of a node that accepted the
  hand-over and was not placed on, and a failure of the order itself; the
  address the rest returns to, the reward address of the node's farm
  (`farmRewardOf`) where it has one, else the node; and that a window that
  passes its `toBlock` without the order's result in it leaves the node
  none of the deposit. A rest below the credit of the successor's placement
  is announced all the same, and the answer and one line at WARNING say
  that the sender of that placement is credited at most the rest, nothing
  where it is 0. For a node of no farm that names no appointee the answer
  states that it is an open
  hand-over, after which the broker suspends the node from reserved orders
  for `openHandoverSuspensionSeconds` and excludes it from the reservation
  to its end; or why none is announced: no reserved order runs, the order
  is not its reservation's current order, a window is recorded, the node's
  `handoverAllowedAfter` is ahead (with its time), no slot fits (with the
  slot and the bound), the wallet holds fewer tokens than the deposit
  (nothing is sent: the broker pulls it from the wallet), the broker's
  refusal by its text or the token's own, a send that ended reverted or
  lost with its reason. `--handover` is taken under a leave as the other
  commands are.
  The window announced is kept, at the look that counts its
  `requestHandover` mined and before the answer, in
  `node/<network>/own_handover.json`, a file of the PoX
  (`node/own_handover.py`): the data owner, the reservation, the order, the
  window's blocks, the deposit, the result's share and the address the rest
  returns to. Where the node's result lands inside its window with an
  acceptor standing and none placed, the broker's switch leaves the window
  with that acceptance: the order's booking pays the share alone and the
  rest waits for the send that ends the acceptance, the placement on the
  acceptor or `fail(id, order, 9)`, which past `toBlock` voids it, records
  nothing on its node, is taken from any wallet, is credited nothing and
  settles the deposit in the same send where the order is booked, by an
  earlier send or by that fail's own booking of an order whose settlement
  outcome the PoX holds. At most once a minute, in the idle loop and in an
  order's run, from the first head above the window's `toBlock` (nothing
  of the data owner is read for it before), the agent reads of the data
  owner `reservationOf(id)` and `pendingOrdersOf(id)` (the order booked
  where it is neither the current order nor a pending one), where it is
  not booked the PoX's `settlementOutcome(order)`, and that fail by
  `eth_call` from the node. Refused `not failable`, `unknown order`, `not
  the reservation's order` or `unknown reservation`, no acceptance stands
  to void and the record is taken out with one line; answered with the
  order not booked and no outcome of it held, nothing is sent; else the
  void is asked of the wallet's queue under `handoverVoid:<order>`, which
  the record names first (its estimate and a quarter, the network's price,
  three sends at most where it reverts), and once mined the line states its
  block and the settlement its receipt's `HandoverGasSettled` names (the
  amount into the reservation's allocation and the amount returned). On a
  chain with a base fee (`hasBaseFee()` of the pricing the data owner's
  `pricing()` names) the void is asked only where its cost, its gas limit
  times the `maxFeePerGas` of the network's price at the head (`gasPrice`
  off EIP-1559) in token weis at the reader's `quote()` `tokenPerPol`,
  stands below the deposit less the share; else nothing is asked, one line
  at WARNING states both figures and that `fail(<reservation>, <order>, 9)`
  from any wallet returns the rest of the deposit, and each later look
  compares again.
  With `<NETWORK>_FARM_ACCEPT` true (and `<NETWORK>_ACCEPT_RESERVED` true on
  a network whose PoX names a broker) the agent accepts a hand-over
  (`node/acceptance.py`): at most once a minute, in the idle loop and in an
  order's run, it reads the `HandoverRequested` logs of the broker the PoX
  names (its first look back to `farmClaimSeconds` before the head, then the
  blocks after the last read up to 8 below the head, in ranges of
  `LOGS_CHUNK_BLOCKS`). An announcement is the node's where the farm it
  records is the node's own (`farmOf`), whatever appointee it names, or
  where it names the node its appointee and its announcing node stands in
  `<NETWORK>_APPOINT_ACCEPT`; an appointment of the node by another node is
  passed over, said once (`The hand-over of order <o> (reservation <r>)
  announced by <node> appoints the node, and <NETWORK>_APPOINT_ACCEPT does
  not name <node>: it is not accepted; ...`). One that names the node its
  appointee is taken at once, one of the node's farm from
  `appointeeClaimSeconds` after the announcement where it names another
  appointee, none past `farmClaimSeconds`, one at a time and none whose
  reservation names another acceptor or the broker refused the node; one
  inside its claim whose reservation names the node the acceptor while the
  agent holds no record of an acceptance (its file lost, its send mined after
  its record ended) is recorded as the node's acceptance and stands as one it
  asked for (`The chain names the node the acceptor of the hand-over of order
  <o> ... and no record named it: it is recorded as the node's acceptance,
  ...`). Each look is made at a head at or past the node's last send to the
  broker and the block its acceptance stands from, and waits for the next one
  where the RPC is behind them. Before `acceptHandover(order)`,
  every read at one head: the node not paused in PoxMatching (`nodeTermsOf`)
  and no pause of it waiting to be mined, which its next `announce` alone
  ends, `minPauseSeconds` after the pause at the earliest: until then the
  hand-over is not accepted and the offer not replaced for it, said once
  (`... is not accepted at block <b>: the node is paused in PoxMatching until
  its next announce`), and it is looked at again to its claim's end; the
  reservation ACTIVE with a broker and the
  announced order its current order with its window, no successor and no
  acceptor; no reason to take no order and no leave; the node's commitment
  open and not suspended and its exclusion passed; the window's template
  version (read at the announcement's block, less those the holder set in
  that block after the announcement, or from the `TemplateSet` logs
  after it where the RPC answers no read there), its strings of a request's
  form and its trustedzone one the node runs; the reader's `reservedOffer`
  of the node's offer with the version's resources, the announced order's
  GFLOPS as the most and the keys of the version's metadata1 (an AVAILABLE
  offer that fits but for its GFLOPS is replaced first by one that states
  the announced order's: while that alone stands against the acceptance,
  between that offer's cancel and its add too, and
  to the claim's end at the most, an integration test or a memory probe that
  runs gives way and none starts); the node's record in force
  past the projected
  time of `toBlock`; no order held on any network of the process whose
  result deadline is unstated or after the successor's due moment; the
  bond of one offer; the broker's `place` answering `not due`, or, below the
  due block while the PoX holds neither a result nor an outcome of the
  announced order, 2^256 - 1 (the call books something of the reservation no
  send has booked yet, a pending order's outcome among them), but where a
  pending order of it ran on the node itself and holds an outcome for which
  the broker excludes the node from the reservation as it books it; and
  `remainingHours` covering the successor's hours; and the node holding the
  image the version's strings name, its compose and its image tree, and their
  stored challenge, as for a placement: what it does not hold yet is
  fetched, each beside the other, the image before every image a
  request waits for, and the acceptance waits for
  it inside the claim (`its image and its challenge are not held yet; they
  are fetched, ...`), one of them refused ends the look at that hand-over
  (`its challenge is refused (<why>)`); while the free disk is short neither
  is fetched and the acceptance waits for the disk (`<what the disk lacks>; it
  is accepted once the disk holds that much, until its claim ends at <time>`),
  and while the node is kept off the image, its securelock not started in an
  earlier run or its certified build not taken, the hand-over is looked at
  again to its claim's end and no offer is replaced for it (`<why>; it is
  accepted once nothing keeps the node off its image, until its claim ends at
  <time>`), each said once. The
  reads are made and the two asked for from the first look that finds the
  announcement: while the offer still states more GFLOPS than the announced
  order, while another appointee's time runs, and while the integration test
  of the trustedzone the strings name is due or runs. Until that test has
  ended the node accepts no hand-over of that trustedzone and replaces no
  offer for one. The image tree of an
  announcement whose reads pass leaves for no other until its claim is
  over or its reads fail. The record of the
  acceptance, `node/<network>/acceptance.json`, a file of the PoX, is
  written before the send (`acceptHandover:<order>`, its estimate and a
  quarter, the network's price); one the broker refuses or reverts is not
  asked again (reverted, or refused as `already accepted`, which the broker
  answers the acceptor itself too, its hand-over is recorded as the node's at
  the first look inside the claim that reads the node the acceptor), and one
  that left the queue unmined is asked again inside the claim where the same reads pass then: it waits while the image or the
  challenge is not held, while the free disk is short (`The node's acceptance
  of ... was not mined and waits to be asked again: <what the disk lacks>; ...`,
  said once), while the node's offer was not read since the agent's
  start or the trustedzone's integration test is waited for as below, and its record
  ends where the claim is over, a leave is asked, a reason to take no order
  stands (the slot on another network aside), the image or the challenge is
  refused or one of those reads fails (`The
  node's acceptance of ... was not mined and is not asked again: <why>; the
  node holds nothing for it`). While it stands no network of the process places an order of
  its own whose result deadline is after the successor's due moment, none
  starts an integration test or the memory probe that may still run at that
  moment (its longest steps take 6,000 s together: the pull of the registry
  image, the fetches, the start and the wait) until the acceptance has ended, on
  another network where others place on the node's offer it is a reason to
  take no order, its offer states at most the announced order's GFLOPS, its
  listing is ended once by `setOfferTip` at its own tip and it is announced
  no more (the heartbeat goes as a beat) but to end a pause (below), no
  renewal or replacement cancels it, and the task slot taken on another
  network holds it back no more; the image and the challenge of the window's version are judged again at each
  look, and fetched again where they are held no longer. While the claim is open (within `farmClaimSeconds` of the
  announcement, before the successor's due block and while no placement
  notice of the placement on the node was read) it is withdrawn once
  (`withdrawAcceptance`) where a reason to take no order arises (the slot on
  another network aside), a leave is asked, the reads before the send no
  longer pass (a trustedzone of the node's whose integration test is due or
  runs is waited for, and is a reason once that test was judged and failed: its
  enclaves started and the object store answered, or the node refuses its
  image; where a failed test was not judged (the registry not read, a file not
  fetched, the environment not prepared or not started, or the object store
  without an answer at the end of its wait or to the read of the
  `context_test.etny` its enclave wrote) it is waited for while its next try
  falls due 600 s or more before the claim's end, and while that try runs until
  240 s before it, and is a reason else; the node's
  offer is judged once it was read since the agent's start) or its
  image or its challenge is refused (one that is not held withdraws none; an
  image tree the placement keeps the node off, as of a request, is refused to
  an acceptance, before it is asked too, and the node's own place on the
  order it accepted is not held back by it),
  and asked again there where its send
  was neither mined nor refused and is no more in the queue (an agent
  stopped before it was signed); one the broker refused is not asked again,
  after a restart either. An acceptance that stands is looked after to its
  end whatever `<NETWORK>_FARM_ACCEPT` and `<NETWORK>_ACCEPT_RESERVED` are
  set to since: while it stands the node renews its commitment to reserved
  orders, and an offer it adds accepts them, as with
  `<NETWORK>_ACCEPT_RESERVED` true; from its end on the setting counts as
  written, and with false an AVAILABLE offer that accepts reserved orders is
  replaced by one that accepts none. Once the claim is closed the acceptance
  stands, and a reason to take no order, an image or a challenge
  refused and a trustedzone whose integration test failed are said once at
  WARNING (`The node holds its offer past the claim of ...`).
  The broker places the successor on an AVAILABLE offer of a node that is not
  paused: while the record stands no reason to take no order and no leave
  cancels the offer or pauses its period. Where the node holds none, both keep
  the next one back while the acceptance can still be withdrawn, and no longer
  once the claim is over or the broker refused the withdrawal. From then on a
  node that is paused is announced all the same, whatever reason or leave
  stands, since its `announce` alone ends the pause: of its AVAILABLE offer,
  `minPauseSeconds` after the pause, which one line says before (`The node is
  paused in PoxMatching while its acceptance of the hand-over of order <o>
  (reservation <r>) stands, which can be withdrawn no more: offer <id> is
  announced for no template at <time>, <n> s after the pause: that announce
  ends the pause`), not from the window's `toBlock` on, and for no template,
  so that no request lists the node before its next look ends that listing by
  `setOfferTip`. What a reason or a leave does to an offer is done at the
  first look after the record ended.
  The broker fails the node `HANDOVER_NOT_SERVED`, a failure and a breach of
  its commitment, in a block at or before the window's `toBlock` where it
  was not placed on more than three times `brokerGraceSeconds` and the
  blocks of that time after a placement notice of the placement on it,
  whatever its own tests answer; past `toBlock` the same send voids the
  acceptance and records nothing on the node. The agent reads the broker's
  `OrderNoticed` logs of the reservation and the announced order over the
  blocks it reads the acceptance's ends over: each notice is written into
  the record and said once at WARNING with its block, its sender and the
  earliest block of that failure; from the first pass after it the
  acceptor's place is read whatever the due block, and handed again at each
  pass whose call answers an order. Once the acceptance ended, an offer that
  states fewer GFLOPS than the record's word gives is replaced in the same
  process. From the successor's due block, at each pass of the idle loop
  while the node holds no order and no placement of its own, the acceptor
  reads the broker's `place(id, [its offer], <the window's strings>)` by
  `eth_call` (`node/keeper_place.py`); the broker takes the acceptor's place
  from the due block on with no grace, and a switch made with none placed
  that waits for the placement is applied in the same send. An order is
  asked of the queue (`acceptorPlace:<id>:<order>`, three sends at most where
  it reverts) and run as an order another party placed; `broker's grace` and
  `not due` wait; `not the acceptor` ends the acceptance; a refusal of the
  strings tries the three versions below, none below the first. An answer of 2^256 - 2 (the
  placement due names the node its acceptor no more once the send's own
  switch and bookings are applied) and one of no order (2^256 - 1: the
  allocation does not cover the order, which the broker records as its
  exhausted wait, among them) ask nothing, each said once, and the place is
  read again at the next passes. A place mined is said by its receipt: the
  order its `OrderPlaced` names on the node with the credit its
  `KeeperRefunded` names (the announcing order's `gPlace`, from the
  announcing node's deposit, at most what is left of it), else that it
  placed no order, the acceptance standing. The acceptance
  ends with the node's order of the reservation placed, a
  `HandoverAcceptanceVoided` log, a `NodeSwapped` log of
  `HANDOVER_NOT_SERVED` (at ERROR), another acceptor, the window closed
  with no hand-over to the node (an announced order a verdict ended, whose
  result `orderResultAt` answers with the time 0, among them), or, at the
  first head more than 8 blocks above the window's `toBlock` with neither
  log, the window passed with no order of the reservation placed on the
  node; from then the reservation is one the agent looks at as any other
  (below), and an order placed on the node's offer runs as an order another
  party placed.
  With `<NETWORK>_ACCEPT_RESERVED` true, on a network whose PoX names a
  broker, while the node keeps an AVAILABLE offer that accepts reserved
  orders and holds no order, no placement of its own and no acceptance, and
  no reason to take no order and no leave stands, the agent looks at most
  once a minute at the broker's reservations (`node/keeper_place.py`):
  `reservationCount`, every reservation it follows and eight ids from a
  cursor that wraps at the count, each read by `place(id, [its offer],
  <the strings of the reservation's current template version>)` by
  `eth_call` (the three versions below, none below the first, where the
  broker refuses the strings). A wallet other than the assigned broker, the holder and the
  placement's acceptor places under the broker's placement notice alone:
  where none stands its `place` records the notice (`OrderNoticed`), answers
  2^256 - 2 and places nothing, and its `place` of the order is taken more
  than `brokerGraceSeconds` and the blocks of that time after the notice.
  One that answers an order, or 2^256 - 2 where `rankedOffers` names the
  node's offer, is followed, in `node/<network>/keeper.json`, a file of the
  PoX. On 2^256 - 2 the agent sends the place that records the notice from
  the first look more than `brokerGraceSeconds` past the first sight by the
  broker's count (`keeperNotice:<id>:<the first sight's block>:<n>`, three
  in a following at most, a reverted one among them); once the broker
  answers an order, the place of the order from that look's block
  (`keeperPlace:<id>:<the first sight's block>`, three sends at most where
  it reverts); each four blocks later for each offer `rankedOffers` names
  before the node's and once the version's image and its stored challenge are
  held (while the placement keeps the node off the image tree, as of a
  request, the place waits: `Reservation <id>: <why>; the node's place
  waits`), its estimate and
  a quarter, the network's price, and the order it places runs as an order
  another party placed. The send that records the notice is credited
  nothing; where a placement of a wallet other than the assigned broker,
  the holder and the acceptor follows under it, the broker credits the
  notice's sender that order's `gContest` from the assigned broker's held
  rewards, at most what they hold, before the placement's own `gPlace`. A
  place mined is said by its receipt: the order placed with every credit,
  the notice recorded, or that it placed nothing. `broker's grace` and an
  answer of no order wait, `not due` waits where no other sender placed the
  order (a sender other than the holder is answered so within
  `replicaAllowanceSeconds` after a new template version), and a trustedzone
  of the network's whose integration test has not passed is waited for; the following
  ends where the order is placed or the broker answers `nothing to place`
  (a reservation paused or with no broker among them), the image or the strings are
  refused, a trustedzone that is none of the network's among them, or the broker answers a reason of the node's offer, `allocation
  exhausted` or `offers invalid`.
  `etny-node.py --withdraw --network <name>` and `etny-node.py --unbond
  --network <name>`, run as root from `node/`, take the node's money out on
  the operator's command.
  Each writes its request,
  `node/<network>/withdraw.json` or `unbond.json`, where none of it stands
  unanswered, which the running agent takes at its standing's next look
  before any other step (the standing looks in the idle loop, and while an
  order runs once a minute where a request of `--leave`, `--withdraw`,
  `--unbond` or `--handover` stands or the standing's send is out) and
  answers once its
  sends are mined; the command prints the answer within 900 s, or says that the
  request stands, whose answer the command run again waits for.
  `--withdraw` sends `withdrawBond` where the amount being unbonded is
  above 0 and its time (`bondOf`'s `withdrawableAt`) has come, then
  `withdrawFor` of the node's ledger balance and of its payout address's
  (`payoutAddressOf`, where it names another address than the node) where
  each is above 0, each on the state the one before left; its answer
  states each amount in token weis, and an amount being unbonded whose time
  has not come, with that time. The amount stated of a send of either
  command is the PoX's log's in the receipt of it, `BondUnbonding` and
  `BondWithdrawn` of the node and `Withdrawn` of the payee, and where the
  receipt holds none (another wallet's `withdrawFor` or the payee's own
  `withdraw` took the balance first) the answer says that the send `moved
  nothing`. A send mined whose receipt was not read, or is the queue file's,
  and one gone from the queue
  between two looks is read by that log on the chain, which those two
  leave too, from the
  block after the one its reading was made at. Where no such log stands the
  answer says of a send mined that `its amount is not read`, and of one gone
  that it ended `unknown`,
  or, where the agent was started again since the send was asked, the next
  look decides on the chain's state anew. `--unbond` is refused while the node holds an offer (the
  leave cancels it, a BOOKED one after its order), while its acceptance of a
  hand-over stands, whose successor the broker places on a bonded node alone,
  or where the running agent took no `--leave`; else it sends `unbond` of the whole bonded
  amount, and its answer states when `--withdraw` takes it and that
  `<NETWORK>_POST_BOND=false` keeps the agent from posting the bond again
  at its next start. Each send goes through the wallet's queue under a key
  of the count of the money commands' sends mined (`standing.json`
  `commands`), written into the request file before it is asked, so that a
  handle or a process started again follows the send out and asks no
  second; a send that ends unmined ends its command, its answer naming
  it. With `<NETWORK>_WITHDRAW_ABOVE_WEI` above 0 the running agent sends
  `withdrawFor` of the node's payout address (`payoutAddressOf`, the node
  itself where it names none) once that address's ledger balance on the
  PoX is above the setting (a balance equal to it stays): the PoX pays the
  whole balance, everything that address holds in the ledger, in the token,
  to that address, and the node's wallet pays the send's gas; several nodes
  that name one payout address each send for the one balance, and a send
  mined after another's moves nothing. The agent decides it at its
  standing's looks in the idle loop where no other step is due (a bond
  that lacks is posted first, out of the ledger balance), its gas limit
  the estimate and a quarter, its price the network's (a price above
  `MAX_FEE_PER_GAS` waits), under a key of the payee and the count of its
  own withdrawals mined, written into `standing.json` before it is asked;
  it sends no `unbond` and no `withdrawBond`, and withdraws nothing while a
  farm's join is stored for the node (`farmJoinOf`), under a ban, a leave
  or `MINIMUM_GAS_AT_START`, while an order of the node stands placed and
  not yet run, while an operator's command stands, and in an order's run.
  Its lines: `The ledger balance of <the node | its payout address
  <address>> on the PoX holds <b> wei of the token, above
  WITHDRAW_ABOVE_WEI (<a>): withdrawFor(<address>) is sent from the node's
  wallet and pays that address its whole balance`, then `withdrawFor paid
  <amount> wei of the token to <the node's wallet | the payout address>
  <address> (block <n>)`, the amount the PoX's `Withdrawn` log names; a
  send refused at its estimate or reverted is kept and not asked again
  before the balance or the payout address changes. The standing's
  tick claims or places no request; the placement places (section "The
  placement"), and claims none.
- The tick reads PoxMatching's
  parameter sets (all of them where their count changed, the last one again
  while it is not in force yet) and sends one heartbeat per slot of
  PoxMatching's `slotSeconds` (one an hour on a testnet) at an offset its
  address gives, at once where its last counted heartbeat is two slots old,
  to PoxMatching alone, none while the node is banned or no set is in
  force; in the last quarter of the slot at the raised price; a send that
  ended is asked for again after a pause of 5 s that doubles to 60 s, until
  the slot ends, with no count of tries. The heartbeat goes on in an order,
  beside an integration test, a memory probe and the pull before a placement,
  and while a pass of the idle loop waits for Kubo, docker or the object store,
  while the node holds its offer and with a wallet under
  `MINIMUM_GAS_AT_START`.
- The reasons the node takes no order stand in one list: its task slot
  taken on another network, docker holding no registry image or no tested LAS
  of a trustedzone the node runs (asked of docker every 300 s at the most,
  after each environment's start and once a tested LAS is kept; no answer of
  docker, a refusal while `docker version` finds no daemon among them,
  leaves the last one standing and makes no test due), docker giving no
  answer to three such looks in turn, each 300 s or more after the one before
  (said once at WARNING, until the first look it answers, the count going on
  over the daily restart; no reason while the node runs no trustedzone that
  has a LAS), the object
  store's bucket or the enclave environment not prepared, the wallet under
  `MINIMUM_GAS_AT_START`, the fee it would offer at the ceiling's
  `<NETWORK>_FEE_CEILING_PAUSE_PERCENT`, and, under a parameter set that
  serves its requests by claims, the runners' default minimum on and its
  score below 0.50. Only where others place on the offer (a set with
  `claims`, an offer that takes reserved orders) a reason also pauses the
  offer's open period, or cancels the AVAILABLE offer where no listing is
  open, and no offer is added while it stands (while an acceptance of a
  hand-over of the node stands as said of it above); elsewhere the offer stays
  listed. A set with `claims` is said in one line: the node sends
  heartbeats there and takes no order.
- An order's challenge, code and input are fetched as section "An order's
  run" states, each tried again until the order's start deadline; the code
  and the input are bounded by `fileMaxBytes` of the parameter set in force
  at the order's approval.
- The memory probe (`probe_run.py`) runs on a network with matching where
  the network names a ValidatorRegistry, `PROBE_IMAGE` a probe and the
  node advertises a capability record, while its bench record
  (`node/<network>/bench.json`) is due: in the same task slot after the due
  integration tests, and as an integration test runs: its registered compose fetched within 16,385 bytes
  and held to the compose form (`its registered compose`), its image tree
  within `ORDER_TREE_MAX_BYTES`, both within 3,600 s, but those of the sizes
  above the one of a bench record that stands within 600 s together in one
  run, each size within an even part of what the larger ones left; the integration bucket
  prepared with the probe's `.env` (`ETNY_NODE_ADDRESS`,
  `ETNY_STORAGE_FREE_BYTES`, `ETNY_EPC_MIB`), the compose the agent writes
  from the form's values, which gives `etny-trustedzone` alone
  `SCONE_EDMM_MODE=disable` and the memory limit of the size and 2 GiB
  (`deploy.resources.limits.memory`; Compose v1 runs that file with
  `--compatibility`, Compose v2 as it stands; the published compose of a
  probe holds neither, an order's and a test's file neither),
  started within 900 s and removed by the project's
  label; `probe.<g>.etny` and `probe.time.<g>.etny` read within 4,096 and
  1,024 bytes. A run that raises removes its environment and its bucket
  before it gives the slot back, and nothing where it had not taken it. A
  smaller size is tried where the larger one has no probe in the image
  registry and where its enclave was started and gave no record that is
  admitted. A size is not judged where a read of the image registry (the
  advertised trustedzone's certificate among them) or of a validator's seat
  gives no answer, where its files are refused or not fetched, where a step of
  the object store gives no answer, the last look for what the enclave wrote
  among them, and where its start fails. Where the stored record that has
  not expired is of that size or a larger one, such a size ends the run
  (`The memory probe failed: probe <g> GiB: <why>`) and the stored record
  stands; where it is of a smaller size or none stands, the next smaller size
  is tried (`Not judged: probe <g> GiB: <why>; no bench record of <g> GiB or
  more stands, and the search goes on below the size`), so that the files of
  one size that nobody serves leave the node the record of a smaller one. The
  largest size above an admitted record's that was not judged is kept beside
  it in `bench.json`: while one is, the sizes above the record's alone are
  tried again after the integration test's backoff (`The memory probe did not
  judge <g> GiB (<n> time(s)): the bench record of <h> GiB stands, and the
  sizes above it alone are tried again in <m> min`), the record is not
  measured again for it, and sizes that were each judged with no record
  admitted are tried again only with the record's re-measure. A
  run that admits no bench record is tried again after the
  integration test's backoff, the largest size first; its end changes no
  integration test's pass.
- The farm step names no payout: the join sets it, and a node with a named
  wallet joins once that wallet's `approveFarm` names the farm.
- The memory figure, the host's total less the larger of
  `OFFER_MEMORY_RESERVE_GIB` (1) and the memory in use (MemAvailable), at
  most 255 GiB, bounds the enclave sizes the memory probe runs at.

## The placement

On a network whose parameter set in force serves its requests without
claims the node places its own order on a DO request (`node/placement.py`).
Each pass of the idle loop, while the node keeps an offer, reads the
requests at one block, at or past the block of the node's last send to the
PoX mined, from the newest down to the first one past the age limit
(section "DO request age"), each request's four strings once. A request is
of one of four kinds:

- out for good: cancelled, pinned to another node, refused for its strings,
  or one whose order with this node is CANCELED (rejected by its data owner
  or by the node, or expired). It stands in `node/<network>/placement.json`,
  a file of the PoX, until the age limit passes it, and is read no more.
- out while the offer stands: the node's offer does not cover it; it is
  judged again once the node keeps another offer.
- not now: everything else that keeps it, judged again at the next pass; a
  BOOKED request once an `OrderRejected` log names it (one `eth_getLogs`
  over the blocks the pass before did not read, up to 8 blocks below the
  pass's block).
- taken up: the PoX answers its placement on the node's offer
  (`_placeOrder` by `eth_call` from the node at the pass's block).

An AVAILABLE request is checked in this order, the first step it does not
pass deciding its kind: its strings UTF-8 text (out for good); pinned to
nobody or to this node
(`getDORequestImages`; another node: out for good); its trustedzone
(metadata1 field 2) one the node runs (a trustedzone of the network whose
integration test has not passed: not now; any other: out for good); its
strings CIDs in canonical text (section "An order's run") and its
metadata3 naming suite 2 by its prefix (`v4:` or `v4s:`; out for good);
the offer covering its cores, memory, storage and bandwidth, the GFLOPS it
asks and its ceiling (`doTerms`' `maxGflops`), the enclave memory its
memory needs and its minimum EPC (`doStamp`; out while the offer stands);
its data owner with fewer than two declined orders of the last 24 h (below;
not now); nothing that keeps the node off its image tree, whether the tree
is held or not (not now, and nothing of it is fetched): no order of the tree
run without its securelock in the last 86,400 s (`REFUSED_BUILD_SECONDS`), no
run of the tree having started it since (section "An order's run"), and,
known once the tree was held, the certified build in it neither
one whose compose is outside the form nor one whose trustedzone the CAS of
every member asked refused, in its log, in an order's run of the last
86,400 s (`REFUSED_BUILD_SECONDS`, a chosen value; `Order <id>: the CAS of
every member asked refused its trustedzone; no request whose image tree holds
its certified build <tree> of <name> is placed on for 86400 s, or until the
integration test of that build passes`: the sweep over the members
that answer and attest came back to one that had refused it, and no start
object was read; the agent's start forgets it), a newer build of the same image in the registry's list
taking that one's place;
the image registry's record of its image tree (`imageDetails`) holding a
certificate (not now) and naming metadata1 field 3 as its compose (out for
good); not reserved (not now), a request that buys rows (a session, or
`relaysPerHour` above 0 in `doTerms`) taken as any other; no reason to take
no order (not now); the
placement's `eth_call`, which answers for the price and the escrow; its
challenge held and of the form, then its image held (below). A request's
`getDORequestImages`, strings, `doTerms`, `doStamp` and data owner
(`_getDORequest`) are read once, its stamp at every pass.

Before it places, a node holds the request's stored challenge (metadata1
field 4): the file is fetched at a pass whose `eth_call` takes the placement,
as an order's run fetches it (within 65,537 bytes, the node's own Kubo and the
gateway beside it), and held to the form of section "An order's run", every
test of a stored challenge the members make that needs no key. A request
whose challenge fails one, or whose content the node refuses, is out for
good, before anything of its image is fetched; one whose challenge is not
fetched is not now and is judged again (`DO request <id>: not now: its
challenge is not held: it is fetched before the node places`). At most four
challenges of a network are fetched at once, each try within 120 s and made
again 300 s later, those not tried yet first (chosen values), so that a
challenge nobody serves holds no other back.

The image of a request is asked for only at a pass whose `eth_call` takes
its placement and whose look finds its challenge held, and the node places on
it once it holds the image: its
compose (metadata1 field 3) stored under `node/<network>/`, its bytes
giving its CID and held to the compose form (section "An order's run"),
and its image tree extracted there. Nothing of the image of a request the
PoX refuses, for its price or otherwise, is fetched, and nothing is asked
for a request while a reason to take no order stands. The images are
fetched on a thread of
their own, one at a time, the first asked first, outside the task slot,
while the passes, the heartbeat and the standing go on, and only the images
the registry records with a
certificate and that compose: the compose within 16,385 bytes, then the
tree within `ORDER_TREE_MAX_BYTES` and the refusals of its unpacking, both
within 3,600 s (`ORDER_FETCH_SECONDS`) a fetch. A compose outside the form,
and a compose or tree whose content the node refuses or that passes its
bound, make the request out for good; an image whose fetch ended without
it is fetched again 300 s later, the next image fetched meanwhile. No image
tree is fetched while the free disk is under `ESR_MIN_FREE_STORAGE_GB` (10),
the least of that of the filesystems of the network's folder, of `/`, of the
object store's data directory and of docker's own data directory (`docker
info`, asked at the
agent's start and, while docker gave none, again before a pull docker
refuses is taken as the image's; where docker gives none, of the first
three): the
image is looked at again every 300 s, a collection of Kubo's is asked, and
one line says so; the image of an order the node holds is fetched whatever
the free disk. At most five image trees of a network stand for requests the
node has not placed on (`IMAGE_TREES_UNPLACED_MAX`, a chosen value): the
trees the agent extracted, less the latest trustedzone images, the tree of a
test or probe that runs, those of the placement in flight and of the order
held, that of a standing acceptance of a hand-over, of a hand-over the node
may accept or of a reservation
the node follows. With five standing, the oldest that no request the PoX
took at the last pass that could place
names leaves before the sixth is fetched: its directory is removed, it is
unpinned and a collection is asked. Where each is named, the oldest leaves so
whose certified build is not known, or whose certified build's compose is not
held (below), or whose images' last pull ended at its bound, and is fetched
again for its requests no sooner than 3,600 s later, nor than it waited for
before (`The image <tree>: it left for the image of another request (its
certified build is not known); it is looked at again in 3600 s`, `(the compose
of its certified build is not held)` and `(the last pull of its images ended
at its bound)` in that place for the two others); while each is named and
lacks none of these the sixth is not fetched, said once. A tree whose pull was
put off for the free disk or for an order of the node, or to which docker gave
no answer, stays. A request whose reads gave no answer at a pass names
what it named before. The image of a hand-over the node may accept is
fetched before every request's, whatever trees stand, the free disk's floor
alone asked (section "PoX 2.0 matching"); that of a reservation the node
follows is fetched in its turn, as a request's. The collection asked runs in the idle loop, at most once
an hour and not while the tree of a request's image is fetched, unless
`IPFS_PERIODIC_GC` is 0. A request whose image is held is
taken up before a newer one whose image is not. The line a node needs is
therefore one that fetches an image tree by
its size ahead of the placement, and, within the start time-out after an
order's approval, the order's code and its input, each up to the parameter
set's `fileMaxBytes`, and the challenge of an order another party placed.

Once the image tree of a request is held, the node finds the certified build
of the request's trustedzone (metadata1 field 2) the tree holds
(`node/certified_builds.py`): the config digest of the tree's
`etny-trustedzone` image, read from the tree's own files, is compared with
those of the builds the image registry lists for the name under the version
`v3` (`trustedZoneVersionsHash`, which holds each image whose certificate was
set), the newest first; where two builds give one digest, the newest is the
build. Each entry and its record are read at the number of one header, at or
past the newest block a pass judged requests at; an RPC that does not hold
that block gives no answer, and the list is read on from there later. The
build's compose (`trustedZoneImageDetails`) is then fetched as the
request's and held to the compose form. A tree whose image is none of the
list's, or that gives no digest, makes the request out for good, once every
build of the list was compared; the image is judged anew for a later request
once the list has grown. While the list, a build the tree might hold or
the build's compose is not read, or the build's record names no compose
(it is read again each time the list is),
the request is not now, its image looked at again every 300 s, one line saying
so (`The image <tree>: its trustedzone's certified build is not known (<why>);
...`, `The image <tree>: the compose of its certified build <build> is not
held (<why>); ...`). Where that compose is outside the form, the node places
on no request of the tree (`The image <tree>: the node places on no request
of it (the compose of the certified build <build> its image tree holds is
outside the form)`). The node reads the list and each build's digest ahead of
the requests, at a handle's start and every 300 s from then on, while no image
is asked for: from the tree it holds of the build, else the tag's link and
the manifest alone through its Kubo, within 60 s a build, one not read being
read again 300 s later and, after each further read that fails, twice as long
after it as the time before, up to 3,600 s (chosen values; an agent started
again begins at 300 s), or at the next look once the node
holds its tree. The digests, and the build found for
each tree the node holds, are kept in
`node/<network>/certified_builds.json`, and the IPFS clean-up keeps the
composes of the builds so found.

The node places one order at a time, the first request the pass took up,
and none while a reason to take no order stands: the task slot is tried,
not waited for, and held from the placement to the order's end; the
placement is written to `placement.json`, and a node pulls a request's
images before it places: docker is made to hold an image for each of the
request's enclaves (its LAS is a tested one), pulled from its image tree by a
local registry as
an order's start pulls them, and their IDs are recorded, so that the
order's start pulls nothing. The pull takes at most 10 minutes
(`PLACEMENT_PULL_SECONDS`, a chosen value: 315 s for its pulls and the rest
for what closes it), and the ends of commands that take no SIGTERM, on the
idle loop's thread, which
makes no other pass meanwhile but the slot's heartbeat and the upkeep of the
open members' windows. The free disk is looked at before the slot is taken, as
before the fetch of an image tree, and once more before the pull, whatever
images docker holds: under
`ESR_MIN_FREE_STORAGE_GB` nothing is pulled and no order is placed on a
request (`The placement waits: the disk holds less than <n> GB free
(ESR_MIN_FREE_STORAGE_GB)`, said once while it is so), no hand-over is
accepted, one the node accepted standing as it is, and the node's own place on
a reservation waits. An order of the node that appears on any network
of the process meanwhile ends the pull within 10 s (`the pull of its enclave
images gave way: order <id> of the node appeared on <network>`): the
placement is given up, and an order another party placed on the node's offer
runs at the same tick. An image one of whose references docker refuses
twice in a pull, the registry answering and the disk not short, makes its
requests out for good at the second pull that ends so, 300 s or more after
the first; any other pull that does not end with every image makes them not
now, tried again 300 s later at the soonest, and after pulls that each ended
at the 315 s, `its enclave images were not pulled within 315 s`, twice as long
each time, up to 4 hours (`PULL_AGAIN_MAX_SECONDS`, a chosen value); the
image of a hand-over the node may accept counts as held meanwhile. The slot is
given back and
nothing is sent (`DO request <id>: no order is placed on it: <why>`), and one
line says it while it stands (`The image
<tree>: its images are not pulled (<why>); it is looked at again <every 300 s,
or in n s>`; for a pull given up for an order, and while the free disk is short,
`The image <tree>: the node places on no request of it now (<why>); ...`).
After a pull the request is judged again at the
next tick before the send is asked. `_placeOrder` then goes through the
wallet's queue of sends (section "The wallet's sends"); the order's id
comes from its receipt's `_orderPlacedEV`, else from the node's last order
(`ordersOfNode`) read at or past its block.
While nothing of the placement's send is signed (it waits in the queue, or
the agent was started again before it was signed) each tick judges the
request again: a reason to take no order, its age, an acceptance of a
hand-over due before its order's result deadline, and a live order of the
node on another request. Where one of them stops
it the send is taken out of the queue, the placement leaves
`placement.json`, the slot is free (`DO request <id>: no order is placed on
it: <why>`) and the next pass judges the request; a send signed is left to
its end. Where the queue holds no send of the placement the node's last
order is read first, and one on the same request and offer is held. A
placement that ends unmined (a lost race among them) decides its request's
kind by the request's status and the refusal, as above, and frees the slot.
The OPEN order is looked at each tick, its status read at the newest block:
from `orderPlacedAt` plus `orderDeclared`'s `startTimeoutSeconds`, by the
newest block's time, the node sends `rejectOrder`; whatever that send's end
(`order must be open` where the approval came first), the order's own status
decides: PROCESSING runs (`process_order` with the request's strings) and
frees the slot after the run, CANCELED makes its request out for good and
frees the slot (`Order <id> is CANCELED (<rejected, expired or
settlementOutcome n>): the task slot is free`). `placement.json` keeps by
data owner the times of the orders that ended declined, which are the
CANCELED ones of `settlementOutcome` 4 (rejected): one the node asked the
reject of at its start time-out, at the time of that ask, and one its data
owner rejected, at the time the node read it CANCELED; an order that expired,
and one approved before the node's reject was mined, which runs, are not
counted. A
request whose data owner has two of them within 24 h (`DECLINED_MAX`,
`LAPSED_SECONDS`, chosen values) is not now, and nothing of it is fetched.
A request pinned to this node is approved by its placement.
The order held stands in `placement.json`, and at the process's start an
OPEN order of the node, named there or the node's last order the chain
shows, takes the slot by the same clock; a PROCESSING one takes it and runs.
Where others place orders on the node's offer (an offer that accepts
reserved orders, or a set with `claims`), each tick that holds neither a
placement nor an order reads `ordersOfNode` at the head and `_getOrder` of
the node's last order: one of the node, OPEN or PROCESSING, is held as one
found at the process's start (`Order <id> of DO request <r> is placed on
the node's offer by another party: ...`); a reserved order, PROCESSING at
its placement, runs at the next look, its deadline its approval plus the
start time-out frozen on it, and the node sends no approval and no reject
of it. A placement and a reject that ends
unapproved cost the node its gas: a node that loses a race to another node
pays the reverted placement, and an order its data owner never approves
holds the node until its start time-out.

A refusal of that `eth_call` is decided by the request's own status at the
same block first: a CANCELED request is out for good and a BOOKED one waits
for an `OrderRejected` log, whatever the text. Of an AVAILABLE request
`node address invalid` is out for good, `cpu core number exceeded`,
`memory size exceeded`, `storage size exceeded`, `bandwidth size exceeded`
and `node above maxGflops` are out while the offer stands, and every other
text, `status must be available` of the node's own offer among them, and a
refusal without one, is not now. No request is judged up to its placement
while a reason to take no order stands or the set in force serves its
requests by claims (said in one line). Each request's kind is logged where
it changed: `DO request <id>: <kind>: <why>`.

## Mirror mode (REPLICATION_ONLY)

`REPLICATION_ONLY=True` runs the agent as a mirror: no SGX, no DP requests, no
task execution. For every configured network it pins the files of the recent
orders' results, every current state of the Enclave State Registry and the
latest body of each CAS session from chain into the Kubo at
`IPFS_CONNECT_URL`, keeps that Kubo peered with the validators' IPFS nodes published on chain and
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
run to its bounds.

A result's text is its node's own. Its file is pinned where its root states at
most `fileMaxBytes` of the parameter set in force at the order's approval
(104,857,600 where none is), above which no member asks for it (`protocol
result: <cid> is not pinned: its root states <n> bytes, more than the <bound>
of fileMaxBytes`, said once). The pin of a result, a state or a session body
is ended where Kubo holds more of it than its root states (a 64th and 1 MiB
more, for the tree's own blocks) and where the free disk falls under
`ESR_MIN_FREE_STORAGE_GB`, and none is begun under it, said once a round
(`Free storage <n>GB is below ESR_MIN_FREE_STORAGE_GB (<floor>GB): this round
pins no state, no result and no session body Kubo does not hold`); a
registered image is bounded below. After a round, at most once per
`IPFS_CLEANUP_INTERVAL_MINUTES`, the mirror judges its pins as a node's
cleanup does, where the last whole scan of the current states is no older than
that interval (`The pins of this network are not cleaned up after this round:
no scan of its registry's current states was whole in the last <n> minutes`
otherwise) and the round read every result and session body the network names:
these and the registered images stay, and a
superseded state, a session body that is the latest no more and the result of
an order past the newest 200 are unpinned `IPFS_PIN_RETENTION_DAYS` after
they were last recorded. After a round that did not read them all, the
superseded states alone are judged so, once an interval (`The results and the
session bodies this network names were not all read this round: of its pins the
superseded states alone are cleaned up`): the CIDs that left the table of the
current states, which `esr_progress.json` names while the pin cache does
(`states_left`). Every other pin stays until a round read all. What was read of
a result, its CID and its bound, stands in that file while its order is one of
the newest 200 (`results_read`), and no later round or start reads it again; a
session whose record was not read is read again by the next round, the later
ones by the same round all the same, and one whose name or body CID is no
UTF-8 text names no body. What a round, the intake or that pass leaves
unpinned is collected after a round, once an hour at most.

A node replicates too, between its orders: a round begins only while no order,
test or probe of the process holds the task slot, and pins nothing more once
one does, a pin under way ended. It pins the current states and the latest session bodies alone;
results and registered images are the mirror's, and what an earlier release
of the agent recorded that it pinned of registered images on a node is
unpinned once: one line counts it, and names what stays, a CID another record
of the node holds and an image whose record names no pin. Each state and body is
pinned only where its root's stated size leaves free both
`ESR_MIN_FREE_STORAGE_GB` and the storage the node's record in force states
on the PoX (`storageGB` of its word), on the network's folder's filesystem
and on `/`, under a watch of the same bound; where that record is not read
nothing is pinned that round.

A pin of the replication that fails ten times (`ESR_PIN_MAX_ATTEMPTS`; a
state's twice a round, any other's once, each within
`ESR_PIN_ATTEMPT_TIMEOUT_SECONDS`, 30 s) is given up for a time and tried once
more 600 s later, then after twice as long each time, 21,600 s at the most; a
CID Kubo holds by then is recorded at once.

The first scan of the Enclave State Registry of an agent with no record of its
own reaches back `ESR_SCAN_LOOKBACK_BLOCKS` blocks (50,000): a state whose last
commit lies before that is not in the table. A mirror is therefore started
with that setting reaching the first block of the registry of each network it
serves: the one setting holds for all of them, so it is the most blocks from a
network's head back to its registry's first.

`IPFS_INTAKE_BIND=host:port` adds the payload intake
(`ipfs_intake.py`). No runner of this line uploads through it: a runner adds
its files through its own IPFS API, and a mirror of this line is run without
`IPFS_INTAKE_BIND`. Its settings, in the environment:
`IPFS_INTAKE_MAX_BYTES` (104857600) the largest body;
`IPFS_INTAKE_RETENTION_SECONDS` (90000) how long an accepted block stays
pinned; `IPFS_INTAKE_MAX_BODIES` (4) the body bytes it holds at
once, in bodies of the largest size (503 past it);
`IPFS_INTAKE_MAX_CHAIN_READS` (32) its chain reads at once (503 past it);
`IPFS_INTAKE_HEADER_SECONDS` (30) and `IPFS_INTAKE_READ_SECONDS`
(30) the time of a request's line and headers and of one read of its
connection; `IPFS_INTAKE_BODY_BYTES_PER_SECOND` (65536) the least rate of a
body (408 below it).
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

Of the 2.0 PoX the mirror binds the PoX as a handle does (section "The 2.0
PoX") and the broker the PoX names, running no integration test and sending
nothing, and reads two things of it from the chain's logs: a request's
metadata strings for the intake (`DORequestData` in the block of
`getDORequestStamp`'s `createdBlock`) and the result (`OrderResult` in the
block `orderResultAt` names) of each of the newest `ESR_RESULT_SCAN_ORDERS`
(200) orders that holds one, whose file the mirror pins. The ESR's state is read by `getState`'s four names, its
object the CID of its kind and digest. Both reads of logs need a chain whose
block numbers are the network's `BLOCK_NUMBERS`: on one that fails that check
the mirror goes on with one WARNING, replicates no order's result and answers
an upload without a signature 503 `the network's requests are not read; lodge
with the request owner's signature`. The intake takes an upload
without a signature only where the request's metadata names its CID,
answered 403 `the DO request does not name this cid` after that one read
and before its body otherwise, and a
payload lodged on the signature of the request's task caller: where the
request's `doTerms` does not hold the reserved flag, its owner, of which
nothing is asked; where it holds the flag, the holder its owner, a contract
answering ERC-165 for `IReservationResolver` (the broker), names through
`holderOf`; a reserved request whose owner finds no holder, or answers no
resolver, is refused. A `doTerms` that answers the terms not recorded is
read again within the chain wait. A request takes at most 300 payloads
(`OWNER_SIGNED_PAYLOADS_PER_REQUEST`), signed or not, lodged or in flight
(429 past it), and an accepted block is released
`IPFS_INTAKE_RETENTION_SECONDS` after its acceptance, unpinned then only
where nothing else of the process holds it.

Settings, in the environment: `ESR_REPLICATION_INTERVAL_SECONDS` (300) is
the cadence of the replication round, which scans the registry for new
registrations and handles one image per round, the most recently registered
of those with the fewest attempts first; `ESR_MIN_FREE_STORAGE_GB`
(10) stops pinning below that free disk, and, on a node, the fetch of a
request's image tree, the pull of its images and every placement on a request
(section "The placement"); `IMAGE_REGISTRY_SCAN_BLOCKS` (200000) is how far back the
first scan looks;
`REGISTERED_IMAGE_MAX_BYTES` (3 GiB), `REGISTERED_COMPOSE_MAX_BYTES` (1 MiB),
`REGISTERED_IMAGE_SCAN_MAX_BYTES` (1 GiB),
`REGISTERED_IMAGE_INFLATE_MAX_BYTES` (2 GiB),
`REGISTERED_IMAGE_PIN_TIMEOUT_SECONDS` (3600),
`REGISTERED_IMAGE_PIN_STALL_SECONDS` (300: a pin that fetches no block for
that long is ended and the image tried later) and
`REGISTERED_IMAGE_VERIFY_TIMEOUT_SECONDS` (900) bound one image's pin.

The bootnode (ipfs.ethernity.cloud) runs it as the docker container
`etny-mirror`: image `etny-mirror:latest` (python:3.10-slim; the packages
`node/dependency_manager.py` pins are installed at the agent's start where
the image lacks them), this repository
bind-mounted at `/app`, working directory `/app/node`, command
`python etny-node.py -k <key> -n <networks>`
(one handle per network it mirrors; each `-unsafe`
twin follows its network), environment
`REPLICATION_ONLY=True`, `IPFS_CONNECT_URL=/ip4/<kubo>/tcp/5001/http`,
`IPFS_SWARM=<the validators' multiaddrs>`,
`ESR_SCAN_LOOKBACK_BLOCKS=<the most blocks from the head of a network it
mirrors back to the first block of that network's registry>`,
`ESR_REPLICATION_INTERVAL_SECONDS=60` and `LOG_LEVEL=info`. It logs
to `/var/log/etny-node.log` in the container.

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

