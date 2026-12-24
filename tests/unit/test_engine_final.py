import itertools
from dataclasses import replace
from datetime import timedelta

import pytest

from helpers import START
from simple_dms import engine
from simple_dms.config import Timing
from simple_dms.state import State

DAY = timedelta(days=1)
SECOND = timedelta(seconds=1)
TIMING = Timing()
DEADLINE = START + 14 * DAY


def armed(**changes):
    state = State(
        status="armed",
        armed_at=START,
        config_digest="d",
        countdown_started_at=START,
        deadline=DEADLINE,
        first_alert_at=DEADLINE - 5 * DAY,
        alerts_sent=TIMING.alerts,
    )
    return replace(state, **changes)


def allowed(state=None, now=DEADLINE, read=True, sealed=True, timing=TIMING):
    return engine.final_allowed(state or armed(), timing, now, mailbox_read=read, sealed_ok=sealed)


def test_the_final_email_is_sent_at_the_deadline():
    assert allowed()
    assert not allowed(now=DEADLINE - SECOND)


def test_every_combination_of_conditions():
    """The final email needs all the conditions: missing any of them is enough to block it."""
    for read, sealed, late, notice, status in itertools.product([True, False], repeat=5):
        state = armed(
            first_alert_at=DEADLINE - DAY if notice else DEADLINE - DAY + SECOND,
            status="armed" if status else "disarmed",
        )
        now = DEADLINE if late else DEADLINE - SECOND
        expected = all((read, sealed, late, notice, status))
        assert allowed(state, now, read, sealed) == expected


def test_no_alert_no_final_email():
    assert not allowed(armed(first_alert_at=None), now=DEADLINE + 100 * DAY)


def test_the_full_notice_is_required_after_a_late_alert():
    state = armed(first_alert_at=DEADLINE + DAY)
    assert not allowed(state, now=DEADLINE + 2 * DAY - SECOND)
    assert allowed(state, now=DEADLINE + 2 * DAY)


@pytest.mark.parametrize("status", ["disarmed", "delivered", "failed"])
def test_other_states_send_nothing(status):
    assert not allowed(armed(status=status))


def test_a_started_delivery_continues_after_a_change_of_timing():
    state = armed(status="delivering", first_alert_at=DEADLINE - DAY)
    longer = replace(TIMING, minimum_notice=5 * DAY)
    assert allowed(state, timing=longer)
    assert not allowed(state, read=False)
    assert not allowed(state, sealed=False)


def test_a_new_countdown_requires_a_new_alert():
    state = engine.restart(armed(), TIMING, DEADLINE - DAY)
    assert state.countdown_started_at == DEADLINE - DAY
    assert state.deadline == DEADLINE + 13 * DAY
    assert state.alerts_sent == ()
    assert state.first_alert_at is None
    assert not allowed(state, now=state.deadline)


def test_due_alerts():
    fresh = armed(alerts_sent=(), first_alert_at=None)
    assert engine.due_alerts(fresh, TIMING, DEADLINE - 5 * DAY - SECOND) == ()
    assert engine.due_alerts(fresh, TIMING, DEADLINE - 5 * DAY) == (5 * DAY,)
    assert engine.due_alerts(fresh, TIMING, DEADLINE - 3 * DAY) == (5 * DAY, 4 * DAY, 3 * DAY)
    sent = armed(alerts_sent=(5 * DAY, 4 * DAY))
    assert engine.due_alerts(sent, TIMING, DEADLINE - 3 * DAY) == (3 * DAY,)
    assert engine.due_alerts(armed(status="disarmed", alerts_sent=()), TIMING, DEADLINE) == ()


def test_next_alert():
    assert engine.next_alert(armed(alerts_sent=()), TIMING) == DEADLINE - 5 * DAY
    assert engine.next_alert(armed(alerts_sent=(5 * DAY,)), TIMING) == DEADLINE - 4 * DAY
    assert engine.next_alert(armed(), TIMING) is None
    assert engine.next_alert(State(), TIMING) is None


def test_earliest_final():
    assert engine.earliest_final(armed(), TIMING, START) == DEADLINE
    late = armed(first_alert_at=DEADLINE)
    assert engine.earliest_final(late, TIMING, START) == DEADLINE + DAY
    before_alerts = armed(first_alert_at=None, alerts_sent=())
    assert engine.earliest_final(before_alerts, TIMING, START) == DEADLINE
    short = Timing(alerts=(timedelta(hours=1),))
    assert engine.earliest_final(before_alerts, short, START) == DEADLINE + timedelta(hours=23)
    assert engine.earliest_final(State(), TIMING, START) is None


def test_clock_errors():
    state = armed(last_check_at=START)
    assert engine.clock_is_behind(state, START - SECOND)
    assert not engine.clock_is_behind(state, START)
    assert not engine.clock_is_behind(State(), START)
