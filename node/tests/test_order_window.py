"""utils: an order's window is counted from the block that placed it, so a run
resumed after a restart gets what is left of it, not the duration over again
(bloxberg testnet order 2019 of 2026-10-23: resumed at 11:12 after its 10:25
placement, it ran a second hour). The placement is read from disk per order
(orders/<id>/placed_at)."""
from utils import ORDER_GRACE_SECONDS, order_placed_at, order_window

PLACED = 1_792_750_000


def left(placed, hours, now):
    """The seconds left of the window order_window gives at `now`."""
    return order_window(placed, hours, now)[1] - now


def test_the_window_is_the_duration_plus_the_grace_from_the_placement():
    assert order_window(PLACED, 1, PLACED) == (PLACED + 3600, PLACED + 3600 + ORDER_GRACE_SECONDS)
    assert left(PLACED, 1, PLACED) == 3600 + ORDER_GRACE_SECONDS
    assert left(PLACED, 2, PLACED + 3600) == 3600 + ORDER_GRACE_SECONDS


def test_a_resumed_run_gets_what_is_left():
    assert left(PLACED, 1, PLACED + 2820) == 900


def test_a_window_that_has_passed_is_negative():
    assert left(PLACED, 1, PLACED + 3600 + ORDER_GRACE_SECONDS + 1) == -1


def test_without_a_placement_the_window_is_the_duration_and_the_grace_from_now():
    assert order_window(None, 1, PLACED) == (None, PLACED + 3600 + ORDER_GRACE_SECONDS)
    assert order_window(0, 1, PLACED) == (None, PLACED + 3600 + ORDER_GRACE_SECONDS)


def test_a_placement_record_is_read(tmp_path):
    (tmp_path / "2019").mkdir()
    (tmp_path / "2019" / "placed_at").write_text(str(PLACED))
    assert order_placed_at(str(tmp_path), 2019) == PLACED


def test_an_order_without_a_record_has_no_placement(tmp_path):
    assert order_placed_at(str(tmp_path), 2018) is None
    (tmp_path / "2017").mkdir()
    (tmp_path / "2017" / "placed_at").write_text("not a number")
    assert order_placed_at(str(tmp_path), 2017) is None
