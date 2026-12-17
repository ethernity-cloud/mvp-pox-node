from pathlib import Path
from os.path import expanduser
import os

# The prefix of a tested LAS's files under a network's base path: its las
# service block las-tested-<trustedzone>.yml and its ID file
# las-tested-<trustedzone>.id (CacheConfig.tested_las_filepath,
# tested_las_id_filepath).
TESTED_LAS_PREFIX = 'las-tested-'
# The pin cache's file under a network's base path (CacheConfig.ipfs_cache_filepath).
IPFS_CACHE_FILE = 'ipfs_cache.txt'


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
        self.auto_update_file_path = base_path / 'auto_update.etny'
        self.heart_beat_log_file_path = base_path / 'heartbeat.etny'
        self.network_cache_filepath = Path(__file__).parent / 'network_cache.txt'
        self.ipfs_version_filepath = Path(__file__).parent / 'ipfs_version.txt'
        self.orders_cache_filepath = base_path / 'orders_cache.txt'
        self.ipfs_cache_filepath = base_path / IPFS_CACHE_FILE
        self.dpreq_filepath = base_path / 'dpreq_cache.txt'
        self.doreq_filepath = base_path / 'doreq_cache.txt'
        # The DO requests refused for their resources, with the four each
        # needs (utils.ResourceRefusals), judged again once the offer serves
        # them.
        self.doreq_resources_filepath = base_path / 'doreq_resources.json'
        self.merged_orders_cache = base_path / 'merged_orders_cache.json'
        self.process_orders_cache_filepath = base_path / 'process_order_data.json'
        # ESR/protocol replication progress, per network: the scan resume
        # points (last scanned block, last scanned order) and the last pinned
        # version per (enclave, key), so replication resumes there on restart.
        self.esr_progress_filepath = base_path / 'esr_progress.json'
        # The passed integration tests and their capability records
        # (capability.RecordStore).
        self.capability_filepath = base_path / 'capability.json'
        # The bench record of this network's memory probe
        # (bench_record.BenchStore).
        self.bench_filepath = base_path / 'bench.json'
        # The idle tick's state kept across process starts, {name: value}
        # (utils.read_cursor, utils.write_cursor): the block cursors of its log
        # scans (DPRequestCancelled and the broker's events), the broker's
        # pending and refused acceptances and started reservations, and the
        # RecordMissing hold (capability.RecordMissingHold).
        self.broker_cursor_filepath = base_path / 'broker_cursor.json'
        # The gas this node's DP requests, placements and started rows used
        # (gas_profile.GasProfile), priced into its tip.
        self.gas_profile_filepath = base_path / 'gas_profile.json'
        # The --handover command's request and the running agent's answer
        # (broker.handover_request_path).
        self.handover_request_filepath = base_path / 'handover.json'
        # The handover this node accepted and the predecessor's gflops, until
        # the successor is placed ({orderId, predecessor_gflops, reservation}).
        self.accepted_handover_filepath = base_path / 'accepted.json'
        # The farm invitation a broker refused (broker.farm_refusal_path).
        self.farm_refusal_filepath = base_path / 'farm.json'

        # The request and order caches built against a network's protocol
        # contract, removed when the contract changes.
        self.contract_caches = (self.orders_cache_filepath, self.dpreq_filepath, self.doreq_filepath,
                                self.doreq_resources_filepath, self.merged_orders_cache,
                                self.process_orders_cache_filepath)

        # Define all cache limits
        self.network_cache_limit = 1
        self.ipfs_version_cache_limit = 10_000
        self.orders_cache_limit = 10_000_000
        self.ipfs_cache_limit = 10_000_000
        self.dpreq_cache_limit = 10_000_000
        self.doreq_cache_limit = 10_000_000
        self.merged_orders_cache_limit = 10_000_000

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
