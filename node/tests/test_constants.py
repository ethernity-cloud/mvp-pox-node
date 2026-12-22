"""constants: the values of PHASE-E-PLAN.md section 10."""
from fractions import Fraction

import constants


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


def test_the_re_measure_margin_is_inside_the_ttl():
    assert 0 < constants.CU_REMEASURE_MARGIN_SECONDS < constants.CU_TTL_SECONDS
    assert constants.INTEGRATION_TEST_SECONDS > 300
