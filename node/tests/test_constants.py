"""constants: the integration test's, the measurement's and the gas
profile's values, and RPC_REPLICA_LAG_BLOCKS, the figure of
session-rows.json times.figures replicaLagBlocks."""
import re
from fractions import Fraction

import constants
from litvm_spec import spec_json


def test_the_phase_e_values():
    assert constants.INTEGRATION_TEST_SECONDS == 900
    assert constants.INTEGRATION_TEST_RETRY_MIN_SECONDS == 600
    assert constants.INTEGRATION_TEST_RETRY_MAX_SECONDS == 6 * 3600
    assert constants.INTEGRATION_TEST_REGISTRY_CHECK_SECONDS == 300
    assert constants.CU_TTL_SECONDS == 604800
    assert constants.CU_REMEASURE_MARGIN_SECONDS == 259200
    assert constants.CU_MAX_GFLOPS == 6400
    assert constants.CU_VERSION_MIN == 4
    assert constants.GAS_PROFILE_ALPHA == Fraction(1, 4)
    assert constants.RPC_REPLICA_LAG_BLOCKS == 8


def test_the_replica_lag_is_the_figure_its_member_states_and_names_the_node_agent_a_holder():
    """The entry replicaLagBlocks of session-rows.json times.figures states
    the figure after "REPLICA_LAG_BLOCKS:" in its blocks text, and its
    holders name the node agent (times.rule: each holder holds its figures
    to that member by a test of its own)."""
    times = spec_json("session-rows.json")["times"]
    assert "each holder holds its figures to this member by a test of its own" in times["rule"]
    (figure,) = [f for f in times["figures"] if f["name"] == "replicaLagBlocks"]
    stated = re.search(r"REPLICA_LAG_BLOCKS: (\d+)", figure["blocks"])
    assert stated is not None and constants.RPC_REPLICA_LAG_BLOCKS == int(stated.group(1))
    assert "the node agent (RPC_REPLICA_LAG_BLOCKS)" in figure["holders"]


def test_the_re_measure_margin_is_inside_the_ttl():
    assert 0 < constants.CU_REMEASURE_MARGIN_SECONDS < constants.CU_TTL_SECONDS
    assert constants.INTEGRATION_TEST_SECONDS > 300
