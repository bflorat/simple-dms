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


def earliest_final(state: State, timing: Timing, now: datetime) -> datetime | None:
    """Earliest time of the final email if no proof of life arrives and every email works."""
    if state.status != "armed" or state.deadline is None:
        return None
    alert = state.first_alert_at or max(now, state.deadline - max(timing.alerts))
    return max(state.deadline, alert + timing.minimum_notice)


def login_wait(timing: Timing, refusals: int) -> timedelta:
    """Wait after this number of consecutive refused logins: it doubles, up to the maximum."""
    factor = 2 ** min(refusals - 1, 64)
    if timing.max_retry_interval / timing.retry_interval <= factor:
        return timing.max_retry_interval
    return timing.retry_interval * factor


def login_refused(state: State, timing: Timing, now: datetime, kind: str, *, first: bool) -> State:
    """`first`: no other login was refused in the same check. `kind`: state.LOGINS."""
    kinds = tuple(dict.fromkeys((*state.refused_logins, kind)))
    if not first:
        return replace(state, refused_logins=kinds)
    refusals = state.login_refusals + 1
    return replace(
        state,
        login_refusals=refusals,
        refused_logins=kinds,
        retry_login_at=now + login_wait(timing, refusals),
    )


def login_accepted(state: State, kind: str) -> State:
    """The wait ends once every kind of login that was refused works again."""
    kinds = tuple(refused for refused in state.refused_logins if refused != kind)
    if kinds:
        return replace(state, refused_logins=kinds)
    return replace(state, login_refusals=0, refused_logins=(), retry_login_at=None)


def warning_due(state: State, timing: Timing, now: datetime) -> bool:
    """Whether to warn about a mailbox that has just failed."""
    last = state.last_mailbox_warning_at
    return state.status in ("armed", "delivering") and (
        last is None or now >= last + timing.mailbox_warning_interval
    )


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
