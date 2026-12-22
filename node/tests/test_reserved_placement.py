"""broker (PHASE-E-PLAN.md E31-E33, F.2, F.5): the supervise decisions and
the acceptance of a handover, which stands until the window's successor is
placed or the window is gone."""
import broker

NOW = 1_800_000_000


def test_an_unmatched_reservation_takes_the_hint_at_once():
    assert broker.supervise_decision('unmatched', broker.NEVER, 300, NOW, False, True) == 'send'
    assert broker.supervise_decision('unmatched', broker.NEVER, 300, NOW, False, None) == 'send'


def test_a_started_reservation_without_an_order_waits_out_the_grace():
    assert broker.supervise_decision('started', NOW - 300, 300, NOW, False, True) == 'wait'
    assert broker.supervise_decision('started', NOW - 301, 300, NOW, False, True) == 'send'
    assert broker.supervise_decision('started', NOW - 301, 300, NOW, True, True) == 'drop'


def test_the_successors_supervise_past_to_block_and_the_grace():
    assert broker.supervise_decision('window', NOW - 100, 300, NOW, False, True) == 'wait'
    assert broker.supervise_decision('window', NOW - 400, 300, NOW, False, True) == 'send'


def test_a_pre_flight_that_would_act_nothing_drops_the_send():
    assert broker.supervise_decision('unmatched', broker.NEVER, 300, NOW, False, False) == 'drop'
    assert broker.supervise_decision('started', NOW - 400, 300, NOW, False, False) == 'drop'


def test_an_acceptance_stands_until_the_successor_is_placed_or_the_window_is_gone():
    accepted = {'orderId': 4101, 'reservation': 7}
    open_window = broker.handover_of((True, 4101, False, 0, 100, 1000))
    placed = broker.handover_of((True, 4101, True, 4102, 100, 1000))
    gone = broker.handover_of((False, 0, False, 0, 0, 0))
    assert broker.acceptance_standing(accepted, open_window) is True
    assert broker.acceptance_standing(accepted, placed) is False
    assert broker.acceptance_standing(accepted, gone) is False
    assert broker.acceptance_standing(accepted, None) is False
    assert broker.acceptance_standing(None, open_window) is False
    assert broker.acceptance_standing({}, open_window) is False
