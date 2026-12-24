"""dry-run: contracts/cli.md and spec.md FR-058."""

import json
from datetime import timedelta

import pytest

from fakes import PDF
from helpers import SECRET_1, SECRET_3
from simple_dms.state import Delivery

ALEX, SAM, KIM = "alex@example.org", "sam@example.org", "kim@example.org"
ALERTS = [f"OK? {left} left" for left in ("5 days", "4 days", "3 days", "2 days", "24 hours")]


@pytest.fixture
def pod(world):
    world.environment["KUBERNETES_SERVICE_HOST"] = "10.0.0.1"
    return world


@pytest.fixture
def armed(pod):
    pod.arm()
    return pod


@pytest.fixture
def computer(world):
    """Three files and no state directory."""
    world.deploy()
    world.state_dir.rmdir()
    return world


def files(world):
    return {p.name: p.read_bytes() for p in world.state_dir.iterdir()}


def body(message):
    return message.get_body().get_content().replace("\r\n", "\n")


def test_every_email_is_displayed_with_its_dates(armed):
    armed.clock.advance(days=1)
    before, logins = files(armed), armed.mail.logins
    code, out, err = armed.run("dry-run")
    assert (code, err) == (0, "")
    positions = [out.index(f"[simple-dms] {title}") for title in ALERTS]
    assert positions == sorted(positions)
    for day in range(10, 16):  # five alerts, then the final email at the deadline
        assert f"2027-01-{day}T13:00:00+01:00" in out
    assert out.count("A message from Alex") == 2
    for text in (ALEX, SAM, KIM, "message.pdf", "reply to this email", "Enter the passphrase"):
        assert text in out
    for secret in (SECRET_1, SECRET_3):
        assert secret not in out
    assert armed.mail.sent == []
    assert armed.mail.logins == logins
    assert files(armed) == before


def test_the_displayed_alerts_are_those_that_will_be_sent(armed):
    out = armed.run("dry-run")[1]
    armed.until_deadline()
    armed.check()
    assert armed.mail.sent
    for _, message in armed.mail.sent:
        assert message["Subject"] in out
        assert body(message).strip() in out


def test_the_final_email_uses_the_note_and_the_title(armed):
    recipients = [{"address": SAM, "note": "In the {blue} envelope."}, {"address": KIM}]
    armed.deploy(recipients=recipients, final__subject="Farewell {x}")
    armed.check(minutes=5)
    out = armed.run("dry-run")[1]
    assert out.count("Farewell {x}") == 2
    assert out.count("In the {blue} envelope.") == 1


def test_a_custom_schedule(pod):
    pod.arm(timing__countdown="2d", timing__alerts=["30h", "1h"], timing__minimum_notice="2h")
    out = pod.run("dry-run")[1]
    assert "30 hours left" in out
    assert "2027-01-02T07:00:00+01:00" in out
    assert "60 minutes left" in out
    assert "5 days" not in out


def test_a_final_email_delayed_by_the_notice(armed):
    armed.check(days=14)
    out = armed.run("dry-run")[1]
    assert "2027-01-16T13:00:00+01:00" in out.split("A message from Alex")[0].split("24 hours")[-1]


# --- Without a countdown ------------------------------------------------------------------------


def no_dates(result, reason):
    code, out, err = result
    assert code == 0
    assert err.count("No dates") == 1
    assert reason in err
    assert f"Deadline: {err.strip()}" in out
    assert "2027-" not in out
    assert all(title in out for title in ALERTS)
    assert SAM in out
    return True


def test_on_the_computer(computer):
    assert no_dates(computer.run("dry-run"), "only in the pod")
    assert not computer.state_dir.exists()


def test_before_the_first_arming(pod):
    pod.deploy()
    pod.check()
    assert no_dates(pod.run("dry-run"), "never been armed")


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"status": "disarmed"}, "is disarmed"),
        ({"status": "delivering", "deliveries": (Delivery(SAM),)}, "is being sent"),
        ({"status": "delivered"}, "was sent"),
        (
            {
                "status": "failed",
                "status_before_failure": "armed",
                "failed_files_digest": "x",
                "status_reason": "x",
            },
            "has failed",
        ),
    ],
)
def test_when_no_countdown_is_running(armed, changes, reason):
    armed.change_state(**changes)
    assert no_dates(armed.run("dry-run"), reason)


def test_with_a_damaged_state(armed):
    (armed.state_dir / "state.json").write_text("{")
    assert no_dates(armed.run("dry-run"), "cannot be used")
    assert (armed.state_dir / "state.json").read_text() == "{"


def test_the_message_is_also_in_the_emails(computer):
    code, _, err = computer.run("dry-run", "--send")
    assert code == 0
    assert "No dates" in err.splitlines()[0]
    assert err.splitlines()[0] in body(computer.mail.sent[0][1])


# --- Configuration ------------------------------------------------------------------------------


def test_without_recipients(world):
    world.deploy(recipients=None)
    code, out, _ = world.run("dry-run")
    assert code == 0
    assert "No recipient is configured" in out
    assert all(title in out for title in ALERTS)
    assert "message.pdf" not in out


def test_an_invalid_configuration(computer):
    computer.deploy(timing__countdown="0d")
    code, out, err = computer.run("dry-run")
    assert (code, out) == (3, "")
    assert "timing.countdown" in err


def test_the_configuration_in_use_is_shown(armed):
    """A rejected change will not be used by the switch."""
    armed.deploy(timing__countdown="0d")
    armed.check(minutes=1)
    assert armed.run("dry-run")[0] == 0


# --- --send -------------------------------------------------------------------------------------


def test_every_email_is_sent_only_to_the_monitored_person(armed):
    before = files(armed)
    code, out, _ = armed.run("dry-run", "--send")
    assert code == 0
    assert [to for to, _ in armed.mail.sent] == [ALEX] * 7
    assert f"Test emails sent to {ALEX}: 7" in out
    for _, message in armed.mail.sent:
        assert message["To"] == ALEX
        assert message["Cc"] is message["Bcc"] is message["Reply-To"] is None
        assert message["Subject"].startswith("[simple-dms] [TEST] ")
        assert body(message).splitlines()[0].startswith("[TEST] ")
    titles = [title.removeprefix("[simple-dms] [TEST] ") for title in armed.titles()]
    assert titles == [*ALERTS, "A message from Alex", "A message from Alex"]
    finals = [message for _, message in armed.mail.sent[5:]]
    for address, message in zip((SAM, KIM), finals, strict=True):
        assert address in body(message)
        [attached] = message.iter_attachments()
        assert (attached.get_filename(), attached.get_content()) == ("message.pdf", PDF)
    after = files(armed)
    assert after.pop("events.jsonl").startswith(before.pop("events.jsonl"))
    assert after == before


def test_events_are_logged_in_the_pod(armed):
    assert armed.run("dry-run", "--send")[2] == ""
    events = armed.logged("email_sent")[-7:]
    assert {(e["email_type"], e["email_role"]) for e in events} == {("dry_run", "monitored_person")}
    assert not armed.logged("final_sent")
    assert not armed.logged("alert_sent")


def test_events_are_only_displayed_on_the_computer(computer):
    _, _, err = computer.run("dry-run", "--send")
    events = [json.loads(line) for line in err.splitlines()[1:]]
    assert [event["event"] for event in events] == ["email_sent"] * 7
    assert not computer.state_dir.exists()


def test_the_countdown_continues_normally_afterwards(armed):
    armed.run("dry-run", "--send")
    armed.mail.sent.clear()
    armed.until_deadline()
    assert len(armed.titles()) == 5
    armed.check()
    assert armed.finals() == [SAM, KIM]


@pytest.mark.parametrize("failure", ["refused", "unreachable"])
def test_a_server_failure_stops_the_attempts(armed, failure):
    if failure == "refused":
        armed.mail.refused_passwords.add(SECRET_3)
    else:
        armed.mail.errors["*"] = "unreachable"
    before, logins = armed.state, armed.mail.logins
    code, out, err = armed.run("dry-run", "--send")
    assert code == 1
    assert failure in err
    assert f"{ALEX}: 0" in out
    assert armed.mail.logins == logins + 1
    assert armed.state == before


def test_a_refused_email_does_not_stop_the_others(armed):
    answers = iter([True])

    def fail_once(to):
        armed.mail.errors = {ALEX: "451 later"} if next(answers, False) else {}

    armed.mail.on_send = fail_once
    code, out, err = armed.run("dry-run", "--send")
    assert code == 1
    assert "451 later" in err
    assert f"{ALEX}: 6" in out


def test_the_countdown_is_the_one_shown_by_status(armed):
    armed.clock.advance(days=2)
    armed.mailbox.receive()
    armed.check()
    deadline = json.loads(armed.run("status", "--json")[1])["deadline"]
    assert deadline == "2027-01-17T12:00:00+00:00"
    assert armed.run("dry-run")[1].count("Deadline: 2027-01-17T13:00:00+01:00") == 5
    assert armed.state.deadline - armed.clock.now == timedelta(days=14)
