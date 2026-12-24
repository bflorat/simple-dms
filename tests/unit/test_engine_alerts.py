"""Alert schedule: spec.md FR-011 and FR-012, user story 3."""

from dataclasses import replace
from datetime import timedelta

import pytest

from helpers import START
from simple_dms import engine
from simple_dms.config import Timing
from simple_dms.state import State

DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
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
    )
    return replace(state, **changes)


def days(*numbers):
    return tuple(number * DAY for number in numbers)


def simulate(state, timing, times):
    """Times at which an alert is sent, if every send works."""
    sent = []
    for now in times:
        if due := engine.due_alerts(state, timing, now):
            sent.append(now)
            state = replace(
                state,
                alerts_sent=state.alerts_sent + due,
                first_alert_at=state.first_alert_at or now,
            )
    return sent, state


def every(step, until, start=START):
    now = start
    while now <= until:
        yield now
        now += step


def test_the_whole_default_schedule():
    sent, state = simulate(armed(), TIMING, every(HOUR, DEADLINE + 30 * DAY))
    assert sent == [DEADLINE - n * DAY for n in (5, 4, 3, 2, 1)]
    assert state.alerts_sent == days(5, 4, 3, 2, 1)


@pytest.mark.parametrize("number", [5, 4, 3, 2, 1])
def test_an_alert_is_due_exactly_at_its_time(number):
    state = armed(alerts_sent=days(*range(5, number, -1)))
    time = DEADLINE - number * DAY
    assert engine.due_alerts(state, TIMING, time - SECOND) == ()
    assert engine.due_alerts(state, TIMING, time) == days(number)


def test_a_custom_schedule():
    timing = replace(TIMING, countdown=2 * DAY, alerts=(30 * HOUR, HOUR, timedelta(minutes=10)))
    deadline = START + 2 * DAY
    sent, _ = simulate(
        armed(deadline=deadline), timing, every(timedelta(minutes=5), deadline + DAY)
    )
    assert sent == [deadline - offset for offset in timing.alerts]


def test_alerts_missed_during_downtime_are_combined():
    resumed = DEADLINE - 2 * DAY - HOUR
    assert engine.due_alerts(armed(), TIMING, resumed) == days(5, 4, 3)
    sent, _ = simulate(armed(), TIMING, every(HOUR, DEADLINE, start=resumed))
    assert sent == [resumed, DEADLINE - 2 * DAY, DEADLINE - DAY]


def test_downtime_beyond_the_deadline():
    resumed = DEADLINE + 3 * DAY
    sent, state = simulate(armed(), TIMING, every(HOUR, resumed + 3 * DAY, start=resumed))
    assert sent == [resumed]
    notice = {"mailbox_read": True, "sealed_ok": True}
    assert not engine.final_allowed(state, TIMING, resumed + DAY - SECOND, **notice)
    assert engine.final_allowed(state, TIMING, resumed + DAY, **notice)


def test_a_proof_of_life_cancels_the_remaining_alerts():
    state = armed(alerts_sent=days(5, 4), first_alert_at=DEADLINE - 5 * DAY)
    proof = DEADLINE - 4 * DAY + HOUR
    state = engine.restart(state, TIMING, proof)
    assert state.first_alert_at is None
    sent, _ = simulate(state, TIMING, every(HOUR, proof + 14 * DAY, start=proof))
    assert sent == [proof + n * DAY for n in (9, 10, 11, 12, 13)]


def test_a_failed_alert_stays_due():
    state = armed()
    for now in (DEADLINE - 5 * DAY, DEADLINE - 5 * DAY + HOUR):
        assert engine.due_alerts(state, TIMING, now) == days(5)
    assert engine.due_alerts(state, TIMING, DEADLINE - 4 * DAY) == days(5, 4)


@pytest.mark.parametrize("status", ["disarmed", "delivering", "delivered", "failed"])
def test_no_alert_unless_armed(status):
    state = armed(status=status)
    assert engine.due_alerts(state, TIMING, DEADLINE + DAY) == ()
    assert engine.next_alert(state, TIMING) is None


def test_the_next_alert():
    assert engine.next_alert(armed(), TIMING) == DEADLINE - 5 * DAY
    assert engine.next_alert(armed(alerts_sent=days(5, 4)), TIMING) == DEADLINE - 3 * DAY
    assert engine.next_alert(armed(alerts_sent=TIMING.alerts), TIMING) is None


def test_the_earliest_final_email_while_alerts_are_late():
    """No alert was accepted: the notice can only start now."""
    now = DEADLINE + 10 * DAY
    assert engine.earliest_final(armed(), TIMING, now) == now + DAY
    assert engine.earliest_final(armed(), TIMING, START) == DEADLINE
    first = armed(first_alert_at=DEADLINE)
    assert engine.earliest_final(first, TIMING, now) == DEADLINE + DAY
