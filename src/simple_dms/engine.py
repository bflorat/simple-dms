"""Pure decisions: what is due now? Rules: data-model.md, "Decision for one check"."""

from dataclasses import replace
from datetime import datetime, timedelta

from simple_dms.config import Timing
from simple_dms.state import State


def clock_is_behind(state: State, now: datetime) -> bool:
    return state.last_check_at is not None and now < state.last_check_at


def restart(state: State, timing: Timing, start: datetime) -> State:
    """Start a full countdown: a new alert and the full notice are required again."""
    return replace(
        state,
        countdown_started_at=start,
        deadline=start + timing.countdown,
        alerts_sent=(),
        first_alert_at=None,
    )


def due_alerts(state: State, timing: Timing, now: datetime) -> tuple[timedelta, ...]:
    """Alerts whose time has come and that were not sent. A single email covers them all."""
    if state.status != "armed" or state.deadline is None:
        return ()
    return tuple(
        offset
        for offset in timing.alerts
        if offset not in state.alerts_sent and now >= state.deadline - offset
    )


def next_alert(state: State, timing: Timing) -> datetime | None:
    if state.status != "armed" or state.deadline is None:
        return None
    waiting = [offset for offset in timing.alerts if offset not in state.alerts_sent]
    return state.deadline - max(waiting) if waiting else None


def earliest_final(state: State, timing: Timing) -> datetime | None:
    """Earliest time of the final email if no proof of life arrives and every email works."""
    if state.status != "armed" or state.deadline is None:
        return None
    alert = state.first_alert_at or state.deadline - max(timing.alerts)
    return max(state.deadline, alert + timing.minimum_notice)


def final_allowed(
    state: State, timing: Timing, now: datetime, *, mailbox_read: bool, sealed_ok: bool
) -> bool:
    """The only place that decides whether the final email can be sent."""
    if not (mailbox_read and sealed_ok):
        return False
    if state.status == "delivering":
        return True  # the other conditions were met when the delivery started
    return (
        state.status == "armed"
        and state.deadline is not None
        and now >= state.deadline
        and state.first_alert_at is not None
        and now >= state.first_alert_at + timing.minimum_notice
    )
