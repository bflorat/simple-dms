"""Unreadable mailbox and refused logins: data-model.md, "Waiting after a failure"."""

import json
from datetime import timedelta

import pytest

from helpers import SECRET_3, START

DAY = timedelta(days=1)
MINUTE = timedelta(minutes=1)
WARNING = "[simple-dms] The mailbox cannot be read"
WAITS = [5, 10, 20, 40, 80, 160, 320, 360, 360]


@pytest.fixture
def armed(world):
    world.arm()
    world.clock.advance(minutes=5)
    return world


def refuse(world, *kinds):
    for kind in kinds or ("reading", "sending"):
        server = world.mailbox if kind == "reading" else world.mail
        server.refused_passwords.add(SECRET_3)


def accept(world):
    world.mailbox.refused_passwords.clear()
    world.mail.refused_passwords.clear()


def wait(world):
    return world.state.retry_login_at - world.clock.now


def logins(world):
    return world.mailbox.logins, world.mail.logins


def status(world):
    return json.loads(world.run("status", "--json")[1]), world.run("status")[1]


def due_alert(world):
    """Move to the time of the first alert, without any check in between."""
    world.clock.now = world.state.deadline - 5 * DAY


# --- Server unreachable -------------------------------------------------------------------------


def test_an_unreachable_mailbox_is_warned_and_retried(armed):
    armed.mailbox.error = "certificate verify failed"
    assert armed.check() == 1
    assert armed.titles() == [WARNING]
    assert "certificate verify failed" in armed.body()
    assert "password" not in armed.body()
    assert armed.logged("mailbox_failed")
    assert armed.logged("warning_sent")
    state = armed.state
    assert state.last_mailbox_warning_at == armed.clock.now
    assert state.retry_mailbox_at == armed.clock.now + 5 * MINUTE
    assert (state.login_refusals, state.retry_login_at) == (0, None)
    before = logins(armed)
    assert armed.check(minutes=4) == 0
    assert logins(armed) == before
    armed.mailbox.error = None
    assert armed.check(minutes=1) == 0
    assert armed.state.last_mailbox_success_at == armed.clock.now
    assert "mailbox" not in armed.state.last_errors


def test_the_retry_interval_does_not_grow_without_a_refusal(armed):
    armed.mailbox.error = "unreachable"
    armed.check()
    for _ in range(20):
        before = armed.mailbox.logins
        armed.check(minutes=5)
        assert armed.mailbox.logins == before + 1


def test_one_warning_per_interval(armed):
    armed.mailbox.error = "unreachable"
    start = armed.clock.now
    armed.check()
    while armed.clock.now < start + 3 * DAY - 5 * MINUTE:
        armed.check(minutes=5)
    assert armed.titles() == [WARNING] * 3


def test_a_new_outage_within_the_interval_is_not_warned_again(armed):
    for _ in range(3):
        armed.mailbox.error = "unreachable"
        armed.check(minutes=5)
        armed.mailbox.error = None
        armed.check(minutes=5)
    assert armed.titles() == [WARNING]


def test_a_custom_warning_interval(world):
    world.arm(timing__mailbox_warning_interval="1h")
    world.mailbox.error = "unreachable"
    for _ in range(25):
        world.check(minutes=5)
    assert world.titles() == [WARNING] * 3


def test_a_failing_warning_is_retried_and_both_errors_are_shown(armed):
    armed.mailbox.error = "mailbox trouble"
    armed.mail.errors["*"] = "sending trouble"
    assert armed.check() == 1
    assert armed.state.last_mailbox_warning_at is None
    assert set(armed.state.last_errors) == {"mailbox", "sending"}
    data, text = status(armed)
    assert set(data["last_errors"]) == {"mailbox", "sending"}
    assert "mailbox trouble" in text
    assert "sending trouble" in text
    armed.mail.errors.clear()
    armed.check(minutes=5)
    assert armed.titles() == [WARNING]
    assert set(armed.state.last_errors) == {"mailbox"}


# --- Final email on hold ------------------------------------------------------------------------


@pytest.mark.parametrize("failure", ["unreachable", "refused"])
def test_the_final_email_is_held_until_the_mailbox_is_read(world, failure):
    world.arm()
    world.until_deadline()
    if failure == "refused":
        refuse(world, "reading")
    else:
        world.mailbox.error = "unreachable"
    for _ in range(60):
        world.check(hours=12)
    assert world.finals() == []
    assert world.titles().count(WARNING) >= 29
    world.mailbox.error = None
    accept(world)
    world.check(hours=6)
    assert len(world.finals()) == 2


def test_a_proof_of_life_received_during_the_outage_counts(world):
    world.arm()
    world.until_deadline()
    refuse(world, "reading")
    world.check()
    world.mailbox.receive()
    received = world.clock.now
    world.check(days=2)
    accept(world)
    world.check(hours=6)
    assert world.finals() == []
    assert world.state.countdown_started_at == received


def test_a_warning_during_delivery(world):
    world.arm()
    world.until_deadline()
    world.mail.errors["sam@example.org"] = "550 no"
    world.check()
    assert world.state.status == "delivering"
    world.mail.errors.clear()
    world.mailbox.error = "unreachable"
    world.check(minutes=5)
    assert world.titles()[-1] == WARNING
    assert world.finals() == ["kim@example.org"]


# --- Refused logins -----------------------------------------------------------------------------


@pytest.mark.parametrize("kinds", [("reading",), ("reading", "sending")])
def test_the_wait_doubles_up_to_the_maximum(armed, kinds):
    refuse(armed, *kinds)
    for number, minutes in enumerate(WAITS, start=1):
        before = logins(armed)
        assert armed.check() == 1
        assert armed.state.login_refusals == number
        assert set(armed.state.refused_logins) == set(kinds)
        assert wait(armed) == minutes * MINUTE
        after = logins(armed)
        assert after[0] == before[0] + 1  # each kind at most once
        assert after[1] <= before[1] + 1
        armed.restart()  # does not shorten the wait
        armed.clock.advance(minutes=minutes, seconds=-1)
        assert armed.check() == 0
        assert logins(armed) == after
        armed.clock.advance(seconds=1)


def test_attempts_in_a_day_with_the_default_values(armed):
    refuse(armed)
    before = armed.mailbox.logins
    start = armed.clock.now
    armed.check()
    while armed.clock.now < start + DAY - 5 * MINUTE:
        armed.check(minutes=5)
    assert armed.mailbox.logins - before == 10


def test_custom_waits(world):
    world.arm(timing__retry_interval="1m", timing__max_retry_interval="3m")
    refuse(world, "reading")
    for expected in (1, 2, 3, 3):
        world.check(minutes=3)
        assert wait(world) == expected * MINUTE


def test_a_very_large_number_of_refusals(armed):
    refuse(armed)
    armed.change_state(
        login_refusals=10**6, refused_logins=("reading",), retry_login_at=armed.clock.now
    )
    armed.check()
    assert wait(armed) == 360 * MINUTE


def test_the_warning_after_a_refused_reading_login(armed):
    refuse(armed, "reading")
    armed.check()
    assert armed.titles() == [WARNING]
    assert "password" in armed.body()
    assert "2027-01-01T13:10:00+01:00" in armed.body()  # next attempt
    assert armed.state.refused_logins == ("reading",)
    assert armed.logged("login_refused")


def test_nothing_is_sent_during_the_wait(armed):
    """Reading and sending use the same account."""
    due_alert(armed)
    refuse(armed, "reading")
    armed.mail.errors["alex@example.org"] = "451 later"
    armed.check()
    armed.mail.errors.clear()
    before = logins(armed)
    armed.check(minutes=4)
    assert logins(armed) == before
    armed.check(minutes=1)
    assert armed.titles()[0] == WARNING
    assert armed.titles()[1].endswith("left")


def test_a_refused_sending_login_also_delays_reading(armed):
    due_alert(armed)
    refuse(armed, "sending")
    assert armed.check() == 1
    state = armed.state
    assert (state.login_refusals, state.refused_logins) == (1, ("sending",))
    assert (state.retry_sending_at, state.alerts_sent) == (None, ())
    before = logins(armed)
    armed.check(minutes=4)
    assert logins(armed) == before
    armed.check(minutes=1)  # reading works, which does not end the refusal of the other kind
    assert armed.state.login_refusals == 2
    assert wait(armed) == 10 * MINUTE
    accept(armed)
    armed.check(minutes=10)
    assert len(armed.titles()) == 1
    assert (armed.state.login_refusals, armed.state.retry_login_at) == (0, None)


def test_a_refused_login_during_delivery(world):
    world.arm()
    world.until_deadline()
    refuse(world, "sending")
    world.check()
    assert world.state.login_refusals == 1
    assert wait(world) == 5 * MINUTE
    accept(world)
    world.check(minutes=4)
    assert world.finals() == []
    world.check(minutes=1)
    assert len(world.finals()) == 2
    assert world.state.login_refusals == 0


def test_a_successful_login_ends_the_wait(armed):
    refuse(armed)
    armed.check()
    armed.check(minutes=5)
    assert armed.state.login_refusals == 2
    accept(armed)
    assert armed.check(minutes=10) == 0  # reading works; nothing had to be sent
    assert armed.state.refused_logins == ("sending",)
    due_alert(armed)
    armed.check()
    state = armed.state
    assert (state.login_refusals, state.refused_logins, state.retry_login_at) == (0, (), None)
    refuse(armed)
    armed.check(minutes=5)
    assert armed.state.login_refusals == 1


def test_an_unreachable_server_does_not_forget_the_refusals(armed):
    refuse(armed, "reading")
    armed.check()
    accept(armed)
    armed.mailbox.error = "unreachable"
    armed.check(minutes=5)
    assert armed.state.login_refusals == 1
    assert armed.state.retry_mailbox_at == armed.clock.now + 5 * MINUTE
    armed.mailbox.error = None
    refuse(armed, "reading")
    armed.check(minutes=5)
    assert armed.state.login_refusals == 2


def test_a_failure_after_the_login_ends_the_wait(armed):
    """The login works: only the folder or the recipient is a problem."""
    refuse(armed, "reading")
    armed.check()
    accept(armed)
    armed.mailbox.error, armed.mailbox.error_after_login = "no such folder", True
    armed.check(minutes=5)
    assert armed.state.login_refusals == 0
    assert armed.state.last_errors["mailbox"].error == "no such folder"
    due_alert(armed)
    refuse(armed, "sending")
    armed.mailbox.error = None
    armed.check()
    assert armed.state.login_refusals == 1
    accept(armed)
    armed.mail.errors["alex@example.org"] = "550 no"
    armed.check(minutes=5)
    assert armed.state.login_refusals == 0
    assert armed.state.retry_sending_at == armed.clock.now + 5 * MINUTE


def test_arming_ends_the_wait(armed):
    refuse(armed)
    armed.check()
    assert armed.run("arm", answers=["y"])[0] == 1  # still refused
    assert armed.state.login_refusals == 1
    accept(armed)
    assert armed.run("arm", answers=["y"])[0] == 0
    assert armed.state.login_refusals == 0
    before = armed.mailbox.logins
    armed.check()
    assert armed.mailbox.logins == before + 1


def test_a_valid_configuration_ends_the_wait(armed):
    refuse(armed)
    armed.check()
    armed.deploy(service_account__password="new-password-1")
    assert armed.check(minutes=1) == 0
    assert armed.state.status == "armed"
    assert armed.state.login_refusals == 0
    assert armed.titles() == ["[simple-dms] New configuration in use"]


@pytest.mark.parametrize("state", ["disarmed", "delivered"])
def test_the_same_waits_without_a_warning_when_not_armed(world, state):
    world.arm()
    if state == "disarmed":
        world.run("disarm")
    else:
        world.until_deadline()
        world.check()
    assert world.state.status == state
    world.mail.sent.clear()
    refuse(world, "reading")
    world.clock.advance(minutes=5)
    for minutes in WAITS:
        before = world.mailbox.logins
        world.check()
        assert wait(world) == minutes * MINUTE
        world.check(minutes=minutes - 1)
        assert world.mailbox.logins == before + 1
        world.clock.advance(minutes=1)
    accept(world)
    world.mailbox.error = "unreachable"
    world.check()
    assert world.state.retry_mailbox_at == world.clock.now + 5 * MINUTE
    assert world.mail.sent == []


def test_an_interruption_after_a_refusal_keeps_the_wait(armed):
    class PowerCut(BaseException):
        pass

    def cut(to):
        raise PowerCut

    refuse(armed, "reading")
    armed.mail.on_send = cut
    with pytest.raises(PowerCut):
        armed.check()
    assert armed.state.login_refusals == 1
    assert wait(armed) == 5 * MINUTE


def test_refusals_are_shown_by_status(armed):
    refuse(armed)
    armed.check()
    armed.check(minutes=5)
    data, text = status(armed)
    assert data["login_refusals"] == 2
    assert data["retry_login_at"] == (START + 20 * MINUTE).isoformat()
    assert set(data["last_errors"]) == {"mailbox", "sending"}
    assert "Refused logins: 2" in text
    assert "2027-01-01T13:20:00+01:00" in text


def test_a_refusal_before_the_first_arming_also_doubles_the_wait(world):
    """Only the notification of the first configuration needs a login."""
    world.deploy()
    test = world.mail.test

    def refused_after_the_test():
        test()
        refuse(world, "sending")

    world.mail.test = refused_after_the_test
    world.check()
    world.mail.test = test
    times = []
    for _ in range(160):
        before = world.mail.logins
        world.check(minutes=1)
        if world.mail.logins != before:
            times.append(int((world.clock.now - START) / MINUTE))
    assert times == [5, 15, 35, 75, 155]
    accept(world)
    world.check(hours=6)
    assert world.titles() == ["[simple-dms] New configuration in use"]


def test_status_never_shows_a_next_attempt_in_the_past(armed):
    """Reading works again, but no email had to be sent: the other login is not tested yet."""
    refuse(armed)
    armed.check()
    accept(armed)
    armed.check(minutes=5)
    text = status(armed)[1]
    assert "Refused logins: 1. Next attempt: as soon as it is needed" in text
    assert "2027-01-01T13:10:00+01:00" not in text.split("Refused logins")[1].splitlines()[0]
