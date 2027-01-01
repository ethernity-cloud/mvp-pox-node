"""The agent's fixed values of PHASE-E-PLAN.md section 10, shared by
etny-node.py and the modules beside it."""
from fractions import Fraction

# The trustedzone's integration test: the wait for its result object, which
# spans the attestation, the two time statements and the benchmark.
INTEGRATION_TEST_SECONDS = 900
# The seconds an integration test and the memory probe have to start their
# enclaves, counted from the end of their fetches (etny-node.py
# __order_start_deadline): the start time-out a PoX 2.0 order carries where
# no parameter set is in force. An order's own deadline is its approval
# plus the start time-out frozen on it (etny-node.py __order_deadline). A
# chosen value; measured on docker 29.9.2, an order whose images docker held
# started its enclaves 94.0 s after it was secured, of which 65.6 s the task
# data's fetch, and integration tests loaded their images 3.9 to 13.7 s
# after they began.
ORDER_START_SECONDS = 900
# The seconds the fetches of an integration test and of the memory probe
# have, counted from their begin: the bound one swarm pin of a fetch has
# (utils.Storage.DOWNLOAD_PIN_SECONDS). Each attempt takes what is left of it.
ORDER_FETCH_SECONDS = 3600
# The most bytes of an order's image tree and of an
# integration test's registered image tree (etny-node.py
# __image_limits, __integration_limits): the content the tree's gets write
# and, for an order, the size its root states (Kubo's files/stat of the root:
# CumulativeSize of a directory, Size of a file, read before the tree is
# fetched) are held to it, and an order or a test whose tree passes it is
# refused. 2 GiB, a chosen value. No setting changes it.
ORDER_TREE_MAX_BYTES = 2_147_483_648
# The most bytes of a file a session's input row names where no parameter
# set is in force at the order's approval (etny-node.py
# __message_max_bytes): the members' figure (pox-smart-contract-litvm
# spec/verdict-word.json memberRecords.sessionFiles). No setting changes it.
SESSION_MESSAGE_MAX_BYTES = 20_971_520
# The most bytes of each of a PoX 2.0 order's code, its input and its
# result.txt where no parameter set is in force at its approval (etny-node.py
# __file_max_bytes). 100 MiB, a chosen value. No setting changes it.
ORDER_DATA_MAX_BYTES = 104_857_600
# The longest benchmark run (t1 - t0) a capability record may carry: the
# validators cancel a request above it (ethernity-cas capability.rs
# BENCHMARK_MAX_SECONDS, reason RunTooLong).
BENCHMARK_MAX_SECONDS = 300
# A failed integration test is tried again after a backoff doubling from the
# minimum to the maximum.
INTEGRATION_TEST_RETRY_MIN_SECONDS = 600
INTEGRATION_TEST_RETRY_MAX_SECONDS = 6 * 3600
# How often the idle loop reads the image registry for a newer trustedzone,
# which makes the passed test of the older one stale.
INTEGRATION_TEST_REGISTRY_CHECK_SECONDS = 300
# The object-store bucket every integration test runs in, which each order's
# preparation cleans too. A trustedzone reads this bucket's .env before that
# of an order's bucket (utils.order_bucket_name).
INTEGRATION_BUCKET = 'etny-bucket-integration'

# A capability record stands for CU_TTL_SECONDS from its t1 (the validators'
# bound); the node re-measures CU_REMEASURE_MARGIN_SECONDS (72 hours) before
# that, the time before a node record's expiry from which its renewal is due
# (pox-smart-contract-litvm spec/record-request.json node.steps).
CU_TTL_SECONDS = 604800
CU_REMEASURE_MARGIN_SECONDS = 259200
# The largest gflops a record may claim, CU_MAX x 100 (6,400; one CU is 100
# GFLOPS): the validators cancel a request above it (ethernity-cas
# capability.rs CU_MAX_GFLOPS, reason GflopsAboveMax).
CU_MAX_GFLOPS = 6400
# The lowest benchmark version (benchmark.json cuv) a record may carry, 4
# (ethernity-cas capability.rs CU_VERSION_MIN, reason CuVersionBelowMinimum).
CU_VERSION_MIN = 4
# The rate bound of a timed record (pox-smart-contract-litvm 2f600f6
# spec/capability-record.json rateBound): a record is refused when
# gflops x 100 x (t1 - t0 - A) x 10^9 > W x (100 + T), W = fullRounds x
# workers x opsPerRound of benchmark.json at cuv 4; a window at or below A
# bounds nothing. A and T are the spec's placeholders (OD16).
BENCHMARK_FULL_ROUNDS = 50000
BENCHMARK_OPS_PER_ROUND = 8388608
RATE_ALLOWANCE_SECONDS = 4
RATE_TOLERANCE_PERCENT = 10

# The weight of a status-1 receipt in the gas profile's moving average.
GAS_PROFILE_ALPHA = Fraction(1, 4)

# How many blocks a read is kept below the head, for the RPC's lagging
# replicas.
RPC_REPLICA_LAG_BLOCKS = 8

# The word a line says for each value of the PoX's settlementOutcome that
# ends an order: 1 validated, 2 invalidated, 3 expired, 4 rejected, 5
# reclaimed (0 is not yet).
OUTCOMES = {1: 'paid', 2: 'refunded', 3: 'expired', 4: 'rejected', 5: 'reclaimed'}
