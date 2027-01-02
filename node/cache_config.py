from pathlib import Path
import os

# The prefix of a tested LAS's files under a network's base path: its las
# service block las-tested-<trustedzone>.yml and its ID file
# las-tested-<trustedzone>.id (CacheConfig.tested_las_filepath,
# tested_las_id_filepath).
TESTED_LAS_PREFIX = 'las-tested-'
# The pin cache's file under a network's base path (CacheConfig.ipfs_cache_filepath).
IPFS_CACHE_FILE = 'ipfs_cache.txt'
# The files under a network's base path of its passed integration tests, of
# its memory probe's bench record and of its replication's progress
# (CacheConfig.capability_filepath, bench_filepath, esr_progress_filepath).
CAPABILITY_FILE = 'capability.json'
BENCH_FILE = 'bench.json'
ESR_PROGRESS_FILE = 'esr_progress.json'
# The file under node/ of the Kubo version each network's handles last read
# (CacheConfig.ipfs_version_filepath).
IPFS_VERSION_FILE = 'ipfs_version.txt'
# The folder of a network's orders under its base path
# (EtnyPoXNode.orders_dir): each order's folder.
ORDERS_DIR = 'orders'
# The file under a network's base path that names the PoX the network's
# state belongs to (CacheConfig.pox_state_paths).
POX_FILE = 'contract.txt'
# The file under a network's base path of the orders whose run has ended
# and whose outcome is not read yet (CacheConfig.verdicts_filepath).
VERDICTS_FILE = 'verdicts.json'


def tested_las_files(base_path):
    """[(trustedzone, ID file, block file)] of the tested LAS ID files under
    the network folder `base_path`, in the order of their names. Raises
    OSError when the folder cannot be listed."""
    found = []
    for name in sorted(os.listdir(base_path)):
        if name.startswith(TESTED_LAS_PREFIX) and name.endswith('.id') and len(name) > len(TESTED_LAS_PREFIX) + 3:
            trustedzone = name[len(TESTED_LAS_PREFIX):-len('.id')]
            found.append((trustedzone, os.path.join(base_path, name),
                          os.path.join(base_path, f'{TESTED_LAS_PREFIX}{trustedzone}.yml')))
    return found


class CacheConfig:
    def __init__(self, base_dir):
        # The network's directory, node/<base_dir>, made once here: every
        # path of the network's files and of its orders
        # (EtnyPoXNode.orders_dir, order_path) is built from it, while each
        # handle moves the process's working directory to its own base path
        # (os.chdir). os.path.abspath resolves Path(__file__).parent against
        # the working directory of this moment where __file__ is relative;
        # where __file__ is absolute (Python 3.11.5 gives an absolute path
        # for a script started by a relative one), it leaves the path as it
        # is.
        base_path = Path(os.path.abspath(Path(__file__).parent / base_dir))
        base_path.mkdir(parents=True, exist_ok=True)
        
        # Define all file paths
        self.base_path = base_path
        self.ipfs_version_filepath = Path(__file__).parent / IPFS_VERSION_FILE
        self.ipfs_cache_filepath = base_path / IPFS_CACHE_FILE
        # ESR/protocol replication progress, per network: the scan resume
        # points (last scanned block, last scanned order) and the last pinned
        # version per (enclave, key), so replication resumes there on restart.
        self.esr_progress_filepath = base_path / ESR_PROGRESS_FILE
        # The passed integration tests and their capability records
        # (capability.RecordStore).
        self.capability_filepath = base_path / CAPABILITY_FILE
        # The bench record of this network's memory probe
        # (bench_record.BenchStore).
        self.bench_filepath = base_path / BENCH_FILE
        # The gas this node's matching transactions used
        # (gas_profile.GasProfile).
        self.gas_profile_filepath = base_path / 'gas_profile.json'
        # The farm invitation a broker refused (broker.farm_join_refused).
        self.farm_refusal_filepath = base_path / 'farm.json'
        # The orders' folders (ORDERS_DIR).
        self.orders_path = base_path / ORDERS_DIR
        # The node's record request and its signatures (record_step.RecordFile).
        self.record_filepath = base_path / 'record.json'
        # The node's offer, its adds, its bond posts and its cancels
        # (standing.StandingFile).
        self.standing_filepath = base_path / 'standing.json'
        # The DO requests out for good of the node's placement
        # (placement.PlacementFile).
        self.placement_filepath = base_path / 'placement.json'
        # The orders whose run has ended and whose outcome is not read yet
        # (verdicts.Verdicts).
        self.verdicts_filepath = base_path / VERDICTS_FILE
        # The node's acceptance of a hand-over of a reserved order
        # (acceptance.AcceptanceFile).
        self.acceptance_filepath = base_path / 'acceptance.json'
        # The reservations the node follows for a keeper's place
        # (keeper_place.KeeperFile).
        self.keeper_filepath = base_path / 'keeper.json'
        # The node's own announced hand-overs and the void of their
        # acceptance (own_handover.HandoverFile).
        self.own_handover_filepath = base_path / 'own_handover.json'

        # The certified builds of the network's trustedzones and those found
        # for the requests' image trees (certified_builds.CertifiedBuilds).
        self.certified_builds_filepath = base_path / 'certified_builds.json'

        # The files and folders of state under the base path that belong to
        # the PoX POX_FILE names, beside the tested LAS files
        # (pox_state_paths). The pin cache is not among them.
        self.pox_state = (self.esr_progress_filepath, self.capability_filepath,
                          self.bench_filepath, self.gas_profile_filepath, self.farm_refusal_filepath,
                          self.orders_path, self.record_filepath, self.standing_filepath, self.placement_filepath,
                          self.verdicts_filepath, self.acceptance_filepath, self.keeper_filepath,
                          self.own_handover_filepath, self.certified_builds_filepath)

        # Define all cache limits
        self.ipfs_version_cache_limit = 10_000
        self.ipfs_cache_limit = 10_000_000

    def tested_las_filepath(self, trustedzone):
        """The las service block of the trustedzone tree that passed this
        node's integration test for trustedzone `trustedzone` (etny-node.py
        __run_integration_test), empty for a tree without a LAS."""
        return self.base_path / f'{TESTED_LAS_PREFIX}{trustedzone}.yml'

    def tested_las_id_filepath(self, trustedzone):
        """The trustedzone tree that passed this node's integration test for
        trustedzone `trustedzone` and the image ID of its LAS, the ID the
        agent read when it pulled that tree, as the JSON object {"tree":
        <tree>, "id": <image ID>} (etny-node.py __keep_tested_las); kept
        beside tested_las_filepath for a tree with a LAS."""
        return self.base_path / f'{TESTED_LAS_PREFIX}{trustedzone}.id'

    def pox_state_paths(self):
        """The paths of pox_state and of every tested LAS file under the base
        path (a name that begins with TESTED_LAS_PREFIX and ends in .id or
        .yml): the state that belongs to the PoX POX_FILE names. Raises
        OSError when the base path cannot be listed."""
        tested = [self.base_path / name for name in sorted(os.listdir(self.base_path))
                  if name.startswith(TESTED_LAS_PREFIX) and name.endswith(('.id', '.yml'))]
        return list(self.pox_state) + tested
