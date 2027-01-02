"""The 24-hour rule of a DO request (placement.within_age): a request is
within its network's do_request_max_age_seconds (DO_REQUEST_MAX_AGE_SECONDS,
86400 by default; <NETWORK>_DO_REQUEST_MAX_AGE_SECONDS sets a network's) when
its createdAt is at least the newest block's timestamp less that many
seconds. The network's figure is config.network_table's of
polygon_amoy_pox20 under the environment each test states."""
import argparse
import os

import pytest

import config
import placement

NETWORK = "polygon_amoy_pox20"
DAY = 86400
# The newest block's timestamp: 2026-11-20T12:40:00Z.
NOW = 1795178400


def max_age(monkeypatch, environment=()):
    """do_request_max_age_seconds of NETWORK from config.network_table, the
    process environment `environment`."""
    monkeypatch.setattr(os, "environ", dict(environment))
    family = NETWORK.split("_")[0].upper()
    parser = argparse.ArgumentParser()
    parser.add_argument("--network", nargs="+")
    config.add_network_override_arguments(parser, [family])
    (network,) = config.parse_networks(parser.parse_args(["--network", NETWORK]), [family])
    return network.do_request_max_age_seconds


@pytest.mark.parametrize("created_at, holds", [
    (NOW, True),
    (NOW - DAY + 60, True),
    (NOW - DAY + 1, True),
    (NOW - DAY, True),
    (NOW - DAY - 1, False),
    (NOW - DAY - 60, False),
    (0, False)],
    ids=["at the head", "23 h 59 before", "a second inside", "at the boundary", "a second outside",
         "24 h 01 before", "at zero"])
def test_a_request_is_within_age_from_the_heads_timestamp_less_86400_s(monkeypatch, created_at, holds):
    age = max_age(monkeypatch)
    assert age == DAY
    assert placement.within_age(created_at, NOW, age) is holds


def test_the_networks_maximum_age_moves_the_boundary(monkeypatch):
    age = max_age(monkeypatch, {f"{NETWORK.upper()}_DO_REQUEST_MAX_AGE_SECONDS": "3600"})
    assert age == 3600
    assert placement.within_age(NOW - 3600, NOW, age) is True
    assert placement.within_age(NOW - 3601, NOW, age) is False
