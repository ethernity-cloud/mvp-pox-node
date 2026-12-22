"""offer_shape (MATCHING-DESIGN.md 7.4; the owner's decisions of
2026-11-23): the offer's memory, min(total - OFFER_MEMORY_RESERVE_GIB,
MemAvailable), and storage, min(total - OFFER_STORAGE_RESERVE_GIB, free), at
usage below and above each reserve, both at most 255; the settings and their
defaults of 1 and 20 GiB."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

import offer_shape

GIB = 2**30
NODE = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("total, available, reserve, figure", [
    (64 * GIB, 63.5 * GIB, 1, 63),   # in use 0.5 GiB, below the reserve: total - reserve
    (64 * GIB, 64 * GIB, 1, 63),     # nothing in use
    (64 * GIB, 40 * GIB, 1, 40),     # in use 24 GiB, above the reserve: what is available
    (64 * GIB, 40.7 * GIB, 1, 40),   # whole GiB, floored
    (64 * GIB, 63.5 * GIB, 4, 60),   # a reserve of 4 GiB
    (GIB // 2, GIB // 2, 1, 0),      # a host below its reserve
])
def test_the_memory_figure(total, available, reserve, figure):
    assert offer_shape.memory_gib(int(total), int(available), reserve) == figure


@pytest.mark.parametrize("total, free, reserve, figure", [
    (500 * GIB, 495 * GIB, 20, 480),  # 5 GiB used, below the reserve: total - reserve
    (500 * GIB, 300 * GIB, 20, 300),  # 200 GiB used, above it: what is free
    (500 * GIB, 495 * GIB, 50, 450),  # a reserve of 50 GiB
    (15 * GIB, 15 * GIB, 20, 0),      # a disk smaller than its reserve
])
def test_the_storage_figure(total, free, reserve, figure):
    assert offer_shape.storage_gib(total, free, reserve) == figure


def test_the_shape_is_at_most_255():
    shape = offer_shape.offer_shape(512 * GIB, 500 * GIB, 1, 4000 * GIB, 3000 * GIB, 20)
    assert shape == offer_shape.Shape(255, 255)
    assert offer_shape.offer_shape(64 * GIB, 40 * GIB, 1, 200 * GIB, 150 * GIB, 20) == offer_shape.Shape(40, 150)


def reserves(environment):
    """config's two reserves in a process started in node/ with
    `environment` over this one's, without the two variables otherwise."""
    env = {k: v for k, v in os.environ.items() if k not in ("OFFER_MEMORY_RESERVE_GIB", "OFFER_STORAGE_RESERVE_GIB")}
    env.update(environment)
    program = ("import sys, types; sys.modules['dependency_manager'] = types.SimpleNamespace("
               "check_dependencies=lambda: None); import config; "
               "print(config.offer_memory_reserve_gib, config.offer_storage_reserve_gib)")
    done = subprocess.run([sys.executable, "-c", program], cwd=NODE, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return tuple(int(v) for v in done.stdout.split())


def test_the_reserves_default_to_1_and_20_gib_and_the_settings_change_them():
    assert reserves({}) == (1, 20)
    assert reserves({"OFFER_MEMORY_RESERVE_GIB": "4", "OFFER_STORAGE_RESERVE_GIB": "50"}) == (4, 50)
