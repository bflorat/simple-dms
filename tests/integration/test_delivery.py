import json
from datetime import timedelta

import pytest

from fakes import PDF
from helpers import START
from simple_dms.config import Timing

DAY = timedelta(days=1)


@pytest.fixture
def due(world):
    """An armed switch at its deadline, with every alert sent."""
    world.arm()
    world.until_deadline()
    world.mail.sent.clear()
    return world


def test_from_arming_to_delivery(world):
    world.arm()
    world.until_deadline()
    assert world.titles() == [f"[simple-dms] OK? {d} left" for d in (
        "5 days", "4 days", "3 days", "2 days", "24 hours",
    )]  # fmt: skip
    assert world.finals() == []
    assert world.check() == 0
    assert world.finals() == ["sam@example.org", "kim@example.org"]
    assert world.state.status == "delivered"
    message = world.mail.sent[-1][1]
    assert next(message.iter_attachments()).get_content() == PDF
    names = [event["event"] for event in world.logged()]
    assert names.count("final_started") == 1
    assert names.count("final_sent") == 2


def test_nothing_is_sent_after_delivery(due):
    due.check()
    due.mail.sent.clear()
    for _ in range(60):
        assert due.check(days=1) == 0
    assert due.mail.sent == []


def test_delivery_within_two_check_intervals(due):
    """SC-002, with a deadline just missed by a check."""
    due.clock.advance(seconds=-1)
    due.change_state(last_check_at=due.clock.now)
    due.check()
    assert due.finals() == []
    due.check(seconds=Timing().check_interval.total_seconds())
    assert len(due.finals()) == 2


def test_a_failed_recipient_does_not_block_the_others_and_is_retried(due):
    due.mail.errors["sam@example.org"] = "550 no"
    assert due.check() == 1
    assert due.finals() == ["kim@example.org"]
    first, second = due.state.deliveries
    assert (first.status, first.attempts, first.sent_at) == ("pending", 1, None)
    assert "550" in first.last_error
    assert (second.status, second.attempts, second.sent_at) == ("sent", 1, due.clock.now)
    assert due.state.status == "delivering"
    due.mail.errors.clear()
    due.check(minutes=4)
    assert due.finals() == ["kim@example.org"]
    due.check(minutes=1)
    assert due.finals() == ["kim@example.org", "sam@example.org"]
    assert due.state.status == "delivered"
    assert due.state.deliveries[0].attempts == 2
    assert due.state.deliveries[0].last_error is None


def test_a_refused_login_stops_the_attempts_of_this_check(due):
    due.mail.refused_passwords.add("app-password-xyz")
    logins = due.mail.logins
    assert due.check() == 1
    assert due.mail.logins == logins + 1
    assert [d.status for d in due.state.deliveries] == ["pending", "pending"]


class PowerCut(BaseException):
    pass


def test_an_interruption_during_a_send_repeats_it(due):
    def cut(to):
        if to == "kim@example.org":
            raise PowerCut

    due.mail.on_send = cut
    with pytest.raises(PowerCut):
        due.check()
    assert [d.status for d in due.state.deliveries] == ["sent", "sending"]
    due.mail.on_send = lambda to: None
    due.restart()
    due.check(minutes=5)
    assert due.finals() == ["sam@example.org", "kim@example.org"]
    assert due.state.status == "delivered"


@pytest.mark.parametrize("write", range(1, 8))
def test_an_interruption_at_any_write_never_loses_a_send(due, monkeypatch, write):
    """A confirmed send is never repeated; an unconfirmed one is."""
    from simple_dms.state import StateStore

    save = StateStore.save
    count = 0

    def cut(store, state):
        nonlocal count
        count += 1
        if count == write:
            raise PowerCut
        save(store, state)

    monkeypatch.setattr(StateStore, "save", cut)
    try:
        due.check()
    except PowerCut:
        monkeypatch.setattr(StateStore, "save", save)
        due.restart()
        due.check(minutes=5)
    finals = due.finals()
    assert set(finals) == {"sam@example.org", "kim@example.org"}
    assert len(finals) <= 3
    assert due.state.status == "delivered"


def test_termination_stops_between_two_sends(due):
    due.checker.stopping = lambda: len(due.mail.sent) >= 1
    due.check()
    assert due.finals() == ["sam@example.org"]
    assert [d.status for d in due.state.deliveries] == ["sent", "pending"]
    due.restart()
    due.check(minutes=1)
    assert due.finals() == ["sam@example.org", "kim@example.org"]


def test_the_mailbox_must_be_read_in_the_same_check(due):
    due.mailbox.error = "unreachable"
    assert due.check() == 1
    due.check(days=30)
    assert due.finals() == []
    due.mailbox.error = None
    due.check(minutes=1)  # still waiting for the retry interval
    assert due.finals() == []
    due.check(minutes=5)
    assert len(due.finals()) == 2


def test_the_full_notice_follows_an_alert_delayed_by_downtime(world):
    world.arm()
    world.check(days=20)
    assert len(world.titles()) == 1
    assert "less than a minute" in world.titles()[0]
    assert world.finals() == []
    world.check(hours=23, minutes=59)
    assert world.finals() == []
    world.check(minutes=1)
    assert len(world.finals()) == 2


def test_no_final_email_while_alerts_fail(world):
    world.arm()
    world.mail.errors["alex@example.org"] = "550 full"
    for _ in range(40):
        world.check(days=1)
    assert world.mail.sent == []
    assert world.state.first_alert_at is None
    world.mail.errors.clear()
    world.check(days=1)
    assert len(world.titles()) == 1
    assert world.finals() == []
    world.check(days=1)
    assert len(world.finals()) == 2


def test_a_failed_alert_waits_for_the_retry_interval(world):
    world.arm()
    world.mail.errors["alex@example.org"] = "451 later"
    assert world.check(days=9) == 1
    logins = world.mail.logins
    assert world.check(minutes=4) == 0
    assert world.mail.logins == logins
    assert "sending" in world.state.last_errors
    world.mail.errors.clear()
    world.check(minutes=1)
    assert len(world.titles()) == 1
    assert "sending" not in world.state.last_errors


def test_files_changed_before_delivery_are_not_sent(due):
    """A damaged PDF is refused; the last valid copy is sent instead."""
    (due.config_dir / "final.pdf").write_bytes(b"damaged")
    due.check()
    message = due.mail.sent[-1][1]
    assert len(due.finals()) == 2
    assert next(message.iter_attachments()).get_content() == PDF


def test_a_pdf_that_does_not_match_is_never_sent(due, monkeypatch):
    from simple_dms import check, sealed

    def damaged(*_):
        raise sealed.SealedError("final.pdf does not match final.check")

    monkeypatch.setattr(check, "verify_checksum", damaged)
    due.check()
    assert due.finals() == []
    assert due.state.status == "armed"
    assert due.logged("config_error")


def test_recipients_changed_during_delivery(due):
    due.mail.errors["sam@example.org"] = "550 no"
    due.mail.errors["kim@example.org"] = "550 no"
    due.check()
    due.mail.errors.clear()
    due.deploy(recipients=[{"address": "Kim@example.org"}, {"address": "new@example.org"}])
    due.check(minutes=5)
    assert due.state.status == "delivered"
    assert sorted(due.finals()) == ["Kim@example.org", "new@example.org"]


def test_a_recipient_already_sent_is_not_sent_again_after_a_change(due):
    due.mail.errors["kim@example.org"] = "550 no"
    due.check()
    due.deploy(recipients=[{"address": "sam@example.org"}, {"address": "new@example.org"}])
    due.check(minutes=5)
    assert due.finals() == ["sam@example.org", "new@example.org"]
    assert due.state.status == "delivered"


def test_a_wrong_clock_stops_everything(due):
    before = due.state
    due.clock.advance(days=-3)
    for _ in range(3):
        assert due.check(minutes=5) == 4
    state = due.state
    assert state.last_check_at == before.last_check_at
    assert state.last_errors["clock"].since == START + 11 * DAY + timedelta(minutes=5)
    assert due.mail.sent == []
    assert len(due.logged("clock_error")) == 1
    due.clock.now = before.last_check_at
    due.check()
    assert "clock" not in due.state.last_errors
    assert due.finals() == []
    due.check(hours=12)
    assert len(due.finals()) == 2


@pytest.mark.parametrize("content", [None, b"{"])
def test_a_missing_or_corrupt_state_sends_nothing(due, content):
    path = due.state_dir / "state.json"
    path.unlink()
    if content:
        path.write_bytes(content)
    assert due.check() == 4
    assert due.mail.sent == []
    assert due.logged("state_error")
    assert path.exists() == bool(content)


def test_only_one_check_at_a_time(due, monkeypatch):
    from simple_dms import state

    monkeypatch.setattr(state, "LOCK_TIMEOUT", 0.0)
    with state.lock(due.state_dir):
        assert due.check() == 5
    assert due.mail.sent == []


def test_an_unavailable_volume_is_an_expected_error(due):
    due.services.state_dir.rename(due.state_dir.with_name("gone"))
    assert due.check() == 1


def test_each_completed_check_writes_the_state(world):
    world.arm()
    for command in ("check", "disarm"):
        world.run(command)
        world.check(minutes=5)
        assert world.state.last_check_at == world.clock.now


def test_a_normal_check_is_fast(due):
    from time import monotonic

    start = monotonic()
    due.check()
    assert monotonic() - start < 30


def test_each_check_records_the_deadline_that_it_evaluated(world):
    def evaluated():
        lines = [json.loads(line) for line in world.stdout.getvalue().splitlines()]
        return [e.get("deadline") for e in lines if e["event"] == "check_finished"][-1]

    world.arm()
    assert evaluated() == world.state.deadline.isoformat()
    world.mailbox.receive(at=world.clock.now + timedelta(minutes=5))
    world.check(minutes=5)
    assert evaluated() == (START + timedelta(days=14, minutes=5)).isoformat()
    world.run("disarm")
    world.check(minutes=5)
    assert evaluated() is None
