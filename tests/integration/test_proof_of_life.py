from datetime import timedelta

import pytest

from helpers import START

DAY = timedelta(days=1)


@pytest.fixture
def armed(world):
    world.arm()
    return world


@pytest.fixture
def due(armed):
    armed.until_deadline()
    armed.mail.sent.clear()
    return armed


def test_a_proof_of_life_restarts_the_countdown_from_its_reception(armed):
    armed.clock.advance(days=3)
    armed.mailbox.receive()
    received = armed.clock.now
    assert armed.check(minutes=4) == 0
    state = armed.state
    assert state.status == "armed"
    assert state.last_proof_at == state.countdown_started_at == received
    assert state.deadline == received + 14 * DAY
    assert state.last_mailbox_success_at == armed.clock.now
    assert armed.titles() == ["[simple-dms] Proof of life accepted"]
    [event] = armed.logged("proof_accepted")
    assert (event["folder"], event["uid"]) == ("INBOX", 1)


def test_after_an_alert_the_alerts_start_again(armed):
    armed.check(days=9)
    assert armed.state.first_alert_at
    armed.mailbox.receive()
    armed.check(minutes=5)
    assert armed.state.alerts_sent == ()
    assert armed.state.first_alert_at is None
    armed.mail.sent.clear()
    armed.check(days=8)
    assert armed.mail.sent == []
    armed.check(days=1)
    assert len(armed.titles()) == 1


def test_several_proofs_receive_a_single_confirmation(armed):
    for _ in range(3):
        armed.clock.advance(hours=1)
        armed.mailbox.receive()
    latest = armed.clock.now
    armed.check(minutes=1)
    assert armed.state.last_proof_at == latest
    assert len(armed.titles()) == 1
    armed.check(minutes=5)
    assert len(armed.titles()) == 1


def test_the_order_of_reception_does_not_matter(armed):
    armed.clock.advance(days=2)
    armed.mailbox.receive(at=armed.clock.now - DAY)
    armed.mailbox.receive(at=armed.clock.now)
    armed.mailbox.receive(at=armed.clock.now - DAY)
    armed.check()
    assert armed.state.countdown_started_at == armed.clock.now


def test_a_proof_never_moves_the_deadline_earlier(armed):
    armed.clock.advance(days=5)
    armed.mailbox.receive(at=START + DAY)
    armed.change_state(countdown_started_at=START + 3 * DAY, deadline=START + 17 * DAY)
    armed.check()
    assert armed.state.deadline == START + 17 * DAY
    assert armed.state.last_proof_at == START + DAY
    assert len(armed.titles()) == 1


def test_a_proof_already_counted_is_ignored(armed):
    armed.clock.advance(days=1)
    armed.mailbox.receive()
    armed.check()
    armed.change_state(mailbox_positions={})  # as after a change of UIDVALIDITY
    armed.check(minutes=5)
    assert len(armed.titles()) == 1
    assert len(armed.logged("proof_accepted")) == 1


def test_a_failed_confirmation_is_retried_without_changing_the_countdown(armed):
    armed.clock.advance(days=1)
    armed.mailbox.receive()
    armed.mail.errors["alex@example.org"] = "451 later"
    assert armed.check() == 1
    deadline = armed.state.deadline
    assert armed.state.pending_confirmation_at
    armed.check(minutes=1)
    armed.mail.errors.clear()
    armed.check(minutes=4)
    assert armed.titles() == ["[simple-dms] Proof of life accepted"]
    assert armed.state.pending_confirmation_at is None
    assert armed.state.deadline == deadline


def test_emails_received_before_arming_do_not_count(world):
    world.deploy()
    world.mailbox.receive(at=START - DAY)
    assert world.run("arm", answers=["y"])[0] == 0
    world.mailbox.receive(at=START - timedelta(hours=1))  # arrives late
    world.check(minutes=5)
    assert world.state.last_proof_at is None
    assert [e["reason"] for e in world.logged("email_rejected")] == ["before_arming"]


def test_a_proof_received_in_the_second_of_arming_counts(world):
    world.clock.now += timedelta(milliseconds=700)
    world.arm()
    world.mailbox.receive(at=START)
    world.check(minutes=5)
    assert world.state.last_proof_at == START


def test_a_proof_after_the_deadline_prevents_the_delivery(due):
    due.clock.advance(minutes=1)
    due.mailbox.receive()
    due.check(minutes=1)
    assert due.finals() == []
    assert due.state.status == "armed"
    assert due.state.deadline == due.state.last_proof_at + 14 * DAY


def test_a_status_request_after_the_deadline_counts_as_a_proof(due):
    due.mailbox.receive("status")
    due.check()
    assert due.finals() == []
    assert due.state.last_proof_at == due.clock.now


def test_a_status_request_before_the_deadline_does_not(armed):
    armed.clock.advance(days=1)
    armed.mailbox.receive("status")
    armed.check()
    assert armed.state.last_proof_at is None
    assert armed.state.deadline == START + 14 * DAY


@pytest.fixture
def partial(due):
    """A delivery in which only the first recipient was contacted."""
    due.mail.errors["kim@example.org"] = "451 later"
    due.check()
    due.mail.errors.clear()
    due.mail.sent.clear()
    return due


def test_a_proof_during_delivery_cancels_and_disarms(partial):
    partial.mailbox.receive()
    partial.check(minutes=5)
    state = partial.state
    assert state.status == "disarmed"
    assert partial.finals() == []
    assert partial.titles() == ["[simple-dms] Final delivery interrupted"]
    assert "sam@example.org" in partial.body()
    assert "kim@example.org" not in partial.body()
    assert state.pending_interruption_at is None
    assert partial.logged("final_cancelled")
    partial.check(days=30)
    assert len(partial.mail.sent) == 1


def test_the_interruption_email_is_retried_while_disarmed(partial):
    partial.mailbox.receive()
    partial.mail.errors["alex@example.org"] = "451 later"
    partial.check(minutes=5)
    assert partial.state.status == "disarmed"
    assert partial.state.pending_interruption_at
    partial.check(minutes=5)
    partial.mail.errors.clear()
    partial.check(minutes=5)
    assert partial.titles() == ["[simple-dms] Final delivery interrupted"]
    partial.check(minutes=5)
    assert len(partial.mail.sent) == 1


def test_arming_again_forgets_the_interruption_email(partial):
    partial.mailbox.receive()
    partial.mail.errors["alex@example.org"] = "451 later"
    partial.check(minutes=5)
    partial.mail.errors.clear()
    assert partial.run("arm")[0] == 0
    partial.check(minutes=5)
    assert partial.mail.sent == []


def test_a_proof_after_the_delivery_is_only_logged(due):
    due.check()
    due.mail.sent.clear()
    due.clock.advance(hours=1)
    due.mailbox.receive()
    due.check()
    assert due.state.status == "delivered"
    assert due.mail.sent == []
    assert [e["reason"] for e in due.logged("email_rejected")] == ["not_armed"]


def test_a_failure_while_disarmed_waits_too(armed):
    armed.run("disarm")
    armed.mailbox.error = "unreachable"
    assert armed.check(minutes=5) == 1
    logins = armed.mailbox.logins
    assert armed.check(minutes=1) == 0
    assert armed.mailbox.logins == logins
    assert armed.state.last_errors["mailbox"].error == "unreachable"
    armed.mailbox.error = None
    armed.check(minutes=5)
    assert armed.state.last_errors == {}


def test_a_long_interruption_extends_the_search(armed):
    armed.check(minutes=5)
    assert armed.mailbox.searches[-1] == armed.clock.now - 2 * DAY
    last_reading = armed.clock.now
    armed.check(days=10)
    assert armed.mailbox.searches[-1] == last_reading


def test_a_refused_login_is_logged_as_such(armed):
    armed.mailbox.refused_passwords.add("app-password-xyz")
    assert armed.check(minutes=5) == 1
    assert armed.logged("mailbox_failed")
    assert armed.logged("login_refused")


def test_arming_needs_every_folder(world):
    world.deploy()
    world.mailbox.error = "no such folder"
    code, _, err = world.run("arm", answers=["y"])
    assert code == 1
    assert "no such folder" in err
    assert not (world.state_dir / "state.json").exists()


def test_rejections_of_the_mailbox_are_logged(armed, monkeypatch):
    from simple_dms.mailbox import Reading, Rejection
    from simple_dms.state import Position

    reading = Reading({"INBOX": Position(1, 9)}, (), (Rejection("INBOX", 9, "sender"),))
    monkeypatch.setattr(armed.mailbox, "read", lambda *_: reading)
    armed.check()
    [event] = armed.logged("email_rejected")
    assert {key: event[key] for key in ("folder", "uid", "reason")} == {
        "folder": "INBOX", "uid": 9, "reason": "sender",
    }  # fmt: skip


def test_a_state_without_any_reading_uses_the_search_period(armed):
    armed.change_state(last_mailbox_success_at=None)
    armed.check(days=10)
    assert armed.mailbox.searches[-1] == armed.clock.now - 2 * DAY
