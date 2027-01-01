"""utils.integration_env / utils.order_env: the keys of each, in the order
their lines are written in, and no other: the wallet as ETNY_NODE_ADDRESS in
both, the integration test's switch in its own alone, ETNY_PROBE_FIRST in the
order's alone and only when asked, as the string 1. An order's challenge
stands on the line directly before its order id, as the trustedzones read
it. Neither holds a setting of the network the agent runs on."""
import utils
from utils import integration_env, order_env

WALLET = "0x470D8B388f4a0AE6bD512b74038c7e87957bb8FE"


def test_the_integration_env_names_the_wallet_and_runs_the_test():
    assert list(integration_env(WALLET).items()) == [
        ("ETNY_RUN_INTEGRATION_TEST", 1), ("ETNY_ORDER_ID", 0), ("ETNY_NODE_ADDRESS", WALLET)]


def test_the_order_env_names_the_challenge_the_order_directly_after_it_and_the_wallet():
    assert list(order_env(74, "challenge-b64", WALLET, False).items()) == [
        ("ETNY_CLIENT_CHALLENGE", "challenge-b64"), ("ETNY_ORDER_ID", 74), ("ETNY_NODE_ADDRESS", WALLET)]


def test_the_order_env_forces_the_probe_only_when_asked_and_as_the_string_1():
    asked = order_env(74, "c", WALLET, True)
    assert asked == {**order_env(74, "c", WALLET, False), "ETNY_PROBE_FIRST": "1"}


def test_the_files_written_from_them_hold_those_lines_alone():
    assert utils.env_file_text(integration_env(WALLET)) == (
        f"ETNY_RUN_INTEGRATION_TEST=1\nETNY_ORDER_ID=0\nETNY_NODE_ADDRESS={WALLET}\n")
    assert utils.env_file_text(order_env(74, "c", WALLET, True)) == (
        f"ETNY_CLIENT_CHALLENGE=c\nETNY_ORDER_ID=74\nETNY_NODE_ADDRESS={WALLET}\nETNY_PROBE_FIRST=1\n")
