"""status and disarm: contracts/cli.md."""

import json
from datetime import timedelta

import pytest

from helpers import SECRET_1, SECRET_3

KEYS = {
    "status", "status_reason", "armed_at", "last_proof_at", "deadline", "remaining_seconds",
    "next_alert_at", "earliest_final_at", "last_check_at", "last_mailbox_success_at", "timing",
    "config_rejected", "recipient_count", "deliveries", "last_errors", "login_refusals",
    "retry_login_at",
}  # fmt: skip


def status(world):
    code, out, err = world.run("status")
    return code, out + err


def data(world):
    code, out, _ = world.run("status", "--json")
    parsed = json.loads(out)
    assert set(parsed) == KEYS
    return code, parsed


def files(world):
    return {p.name: p.read_bytes() for p in world.state_dir.iterdir()}


def test_an_armed_switch(world):
    world.arm()
    world.clock.advance(days=2)
    world.mailbox.receive()
    world.check()
    world.check(days=1)
    before = files(world)
    code, text = status(world)
    assert code == 0
    for part in (
        "armed",
        "13 days",  # remaining
        "2027-01-17T13:00:00+01:00",  # deadline and earliest final email
        "2027-01-03T13:00:00+01:00",  # last proof of life
        "2027-01-12T13:00:00+01:00",  # next alert
        "2027-01-04T13:00:00+01:00",  # last check and mailbox reading
        "timing.countdown: 14d",
        "timing.max_retry_interval: 6h",
        "sam@example.org",
        "kim@example.org",
    ):
        assert part in text
    assert files(world) == before
    code, parsed = data(world)
    assert code == 0
    assert parsed["status"] == "armed"
    assert parsed["remaining_seconds"] == 13 * 86400
    assert parsed["deadline"] == "2027-01-17T12:00:00+00:00"
    assert parsed["next_alert_at"] == "2027-01-12T12:00:00+00:00"
    assert parsed["earliest_final_at"] == "2027-01-17T12:00:00+00:00"
    assert parsed["timing"]["countdown"] == 14 * 86400
    assert parsed["timing"]["alerts"] == [d * 86400 for d in (5, 4, 3, 2, 1)]
    assert parsed["recipient_count"] == 2
    assert parsed["config_rejected"] is False
    assert parsed["login_refusals"] == 0
    assert parsed["retry_login_at"] is None
    assert files(world) == before


def test_a_disarmed_switch(world):
    world.arm()
    world.run("disarm")
    code, text = status(world)
    assert code == 0
    assert "disarmed" in text
    assert "2027-01-15" not in text
    parsed = data(world)[1]
    assert parsed["status"] == "disarmed"
    assert parsed["deadline"] is parsed["remaining_seconds"] is parsed["next_alert_at"] is None


def test_a_delivery_in_progress_then_finished(world):
    world.arm()
    world.until_deadline()
    world.mail.errors["kim@example.org"] = "550 unknown user"
    world.check()
    _, text = status(world)
    assert "being sent" in text
    assert "550 unknown user" in text
    parsed = data(world)[1]
    assert [d["status"] for d in parsed["deliveries"]] == ["sent", "pending"]
    assert parsed["last_errors"]["sending"]["error"]
    world.mail.errors.clear()
    world.check(minutes=5)
    code, text = status(world)
    assert code == 0
    assert "was sent to every recipient" in text


def test_an_interrupted_send(world):
    world.arm()
    from simple_dms.state import Delivery

    world.change_state(status="delivering", deliveries=(Delivery("sam@example.org", "sending", 1),))
    assert "sam@example.org" in status(world)[1]


def test_a_failed_switch_says_so_first(world):
    world.arm()
    world.mailbox.refused_passwords.add("another-password")
    world.deploy(service_account__password="another-password")
    world.check(minutes=1)
    code, out, _ = world.run("status")
    assert code == 0
    assert "failed" in out.splitlines()[0]
    assert "refused" in out
    assert "simple-dms arm" in out
    parsed = data(world)[1]
    assert parsed["status"] == "failed"
    assert parsed["status_reason"]
    assert parsed["deadline"] is None


def test_errors_are_shown(world):
    world.arm()
    world.mailbox.error = "connection {refused} %s"
    world.check(minutes=5)
    code, text = status(world)
    assert code == 0
    assert "connection {refused} %s" in text
    assert data(world)[1]["last_errors"]["mailbox"]["since"] == "2027-01-01T12:05:00+00:00"


def test_a_rejected_configuration_is_shown(world):
    world.arm()
    world.deploy(timing__countdown="0d")
    world.check(minutes=1)
    code, text = status(world)
    assert code == 0
    assert "was rejected" in text
    assert "timing.countdown" in text
    assert data(world)[1]["config_rejected"] is True


@pytest.mark.parametrize("valid", [True, False])
def test_before_the_first_arming(world, valid):
    world.deploy(timing__countdown="14d" if valid else "0d")
    code, text = status(world)
    assert code == 4
    assert "never been armed" in text
    assert ("configuration is valid" in text) == valid
    assert ("timing.countdown" in text and "0d" not in text) or valid
    code, parsed = data(world)
    assert code == 4
    assert parsed["status"] is None
    assert not list(world.state_dir.iterdir())


def test_a_damaged_state(world):
    world.arm()
    (world.state_dir / "state.json").write_text("{")
    code, text = status(world)
    assert code == 4
    assert "damaged" in text
    assert data(world)[0] == 4


def test_without_recipients(world):
    world.deploy(recipients=None)
    world.check()
    assert "No recipient" in status(world)[1]
    assert data(world)[1]["recipient_count"] == 0


def test_without_a_readable_configuration(world):
    world.arm()
    for directory in (world.config_dir, world.active_dir):
        for path in directory.iterdir():
            path.unlink()
    code, text = status(world)
    assert code == 0
    assert "armed" in text
    assert "not available" in text
    parsed = data(world)[1]
    assert parsed["timing"] is parsed["recipient_count"] is None
    assert parsed["status"] == "armed"


def test_the_latest_configuration_is_waiting_for_a_check(world):
    """Before the next check, the settings in effect are still the previous ones."""
    world.arm()
    world.deploy(timing__countdown="30d")
    assert "timing.countdown: 14d" in status(world)[1]


def test_status_contains_no_secret(world):
    world.arm()
    everything = "".join(world.run("status", *options)[1] for options in ([], ["--json"]))
    assert SECRET_1 not in everything
    assert SECRET_3 not in everything


def test_an_earliest_final_email_delayed_by_the_notice(world):
    world.arm()
    world.check(days=14)
    assert data(world)[1]["earliest_final_at"] == "2027-01-16T12:00:00+00:00"
    assert "2027-01-16T13:00:00+01:00" in status(world)[1]


def test_refused_logins_are_shown(world):
    world.arm()
    world.change_state(
        login_refusals=2,
        refused_logins=("reading",),
        retry_login_at=world.clock.now + timedelta(minutes=10),
    )
    _, text = status(world)
    assert "2" in text
    assert "2027-01-01T13:10:00+01:00" in text


@pytest.mark.parametrize(
    ("folders", "warned"), [(("INBOX",), True), (("INBOX", "Spam"), False), (("Spam",), False)]
)
def test_a_junk_folder_that_is_not_read(world, folders, warned):
    world.mailbox.read_folders = folders
    world.arm()
    code, text = status(world)
    assert code == 0
    assert ("junk folder" in text) == warned


def test_the_junk_folder_warning_follows_the_latest_reading(world):
    world.arm()
    world.mailbox.read_folders = ("INBOX", "Spam")
    world.check(minutes=5)
    assert "junk folder" not in status(world)[1]


# --- disarm ---------------------------------------------------------------------------------------


def test_disarming_cancels_everything(world):
    world.arm()
    code, out, _ = world.run("disarm")
    assert code == 0
    assert "disarmed" in out
    assert world.logged("disarmed")
    for _ in range(30):
        world.check(days=1)
    assert world.mail.sent == []


def test_disarming_during_a_delivery(world):
    world.arm()
    world.until_deadline()
    world.mail.errors["kim@example.org"] = "451 later"
    world.check()
    world.mail.errors.clear()
    world.run("disarm")
    world.mail.sent.clear()
    world.check(minutes=5)
    assert world.mail.sent == []


def test_disarming_forgets_a_pending_confirmation(world):
    world.arm()
    world.mailbox.receive()
    world.mail.errors["alex@example.org"] = "451 later"
    world.check(minutes=1)
    world.mail.errors.clear()
    world.run("disarm")
    world.check(minutes=5)
    assert world.mail.sent == []


@pytest.mark.parametrize("status_before", ["disarmed", "delivered"])
def test_disarming_when_nothing_is_pending(world, status_before):
    world.arm()
    if status_before == "delivered":
        world.until_deadline()
        world.check()
    else:
        world.run("disarm")
    before = world.state
    assert world.run("disarm")[0] == 0
    assert world.state == before
    assert before.status == status_before


@pytest.mark.parametrize("content", [None, "{"])
def test_disarming_without_a_readable_state(world, content):
    if content:
        (world.state_dir / "state.json").write_text(content)
    assert world.run("disarm")[0] == 4


def test_disarming_an_unavailable_volume(world):
    world.state_dir.rmdir()
    assert world.run("disarm")[0] == 1


def test_a_state_without_a_reason(world):
    world.arm()
    world.change_state(status_reason=None)
    assert "Reason" not in status(world)[1]
