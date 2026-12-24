"""Status reply: contracts/emails.md."""

from dataclasses import replace
from datetime import timedelta

import pytest

from helpers import SECRET_1, SECRET_3, START, toml
from simple_dms import config as c
from simple_dms import engine, messages
from simple_dms.i18n import LANGUAGES
from simple_dms.state import Delivery, Failure, State

DAY = timedelta(days=1)
NOW = START + 3 * DAY
CONFIG = c.parse(toml())
STATE = replace(
    engine.restart(
        State(status="armed", armed_at=START, config_digest="d"), CONFIG.timing, START + DAY
    ),
    last_proof_at=START + DAY,
    last_check_at=NOW - timedelta(minutes=5),
    last_mailbox_success_at=NOW,
)
DELIVERIES = (
    Delivery("sam@example.org", "sent", 1, START),
    Delivery("kim@example.org", "pending", 1, None, "550 kim@example.org"),
)


def reply(state=STATE, requested_at=NOW, rejected=False, config=CONFIG):
    return messages.status_reply(config, state, NOW, requested_at, rejected)


def test_the_reply_of_an_armed_switch():
    email = reply()
    assert (email.email_type, email.role) == ("status", "monitored_person")
    assert email.to == "alex@example.org"
    assert "simple-dms" in email.subject
    for text in (
        "The switch is armed",
        "Time remaining: 12 days",
        "Deadline: 2027-01-16T13:00:00+01:00",
        "Next alert: 2027-01-11T13:00:00+01:00",
        "Last proof of life: 2027-01-02T13:00:00+01:00",
        "Last successful mailbox reading: 2027-01-04T13:00:00+01:00",
        "did not change the countdown",
    ):
        assert text in email.body
    for text in ("Error", "rejected", "example.org", SECRET_1):
        assert text not in email.body


@pytest.mark.parametrize(
    ("status", "text"),
    [
        ("disarmed", "The switch is disarmed"),
        ("delivering", "The final message is being sent"),
        ("delivered", "The final message was sent to every recipient"),
    ],
)
def test_the_other_states(status, text):
    body = reply(replace(STATE, status=status, deliveries=DELIVERIES)).body
    assert text in body
    assert "Time remaining" not in body
    assert "Next alert" not in body
    assert ("Deadline" in body) == (status == "delivering")
    assert "example.org" not in body


def test_a_request_that_restarted_the_countdown():
    body = reply(requested_at=STATE.last_proof_at).body
    assert "counted as a proof of life" in body
    assert "countdown has restarted" in body
    assert "did not change" not in body


def test_a_request_that_interrupted_the_delivery():
    state = replace(STATE, status="disarmed", deliveries=DELIVERIES)
    body = reply(state, requested_at=STATE.last_proof_at).body
    assert "counted as a proof of life" in body
    assert "remaining emails were cancelled" in body
    assert "example.org" not in body


def test_a_switch_disarmed_by_command_was_not_interrupted():
    body = reply(replace(STATE, status="disarmed"), requested_at=STATE.last_proof_at).body
    assert "cancelled" not in body


def test_errors_and_a_rejected_configuration():
    errors = {
        "sending": Failure(f"550 <Sam@example.org> {SECRET_1} {SECRET_3}", START),
        "config": Failure("old@example.net", START),
    }
    state = replace(STATE, last_errors=errors, deliveries=(Delivery("old@example.net"),))
    email = reply(state, rejected=True)
    assert "Error (sending) since 2027-01-01T13:00:00+01:00: 550" in email.body
    assert "The latest configuration was rejected" in email.body
    for text in ("Sam@example.org", "old@example.net", SECRET_1, SECRET_3):
        assert not c.contains(email.body, text)


def test_missing_times():
    state = replace(STATE, last_proof_at=None, last_mailbox_success_at=None)
    assert "Last proof of life: none" in reply(state).body


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_title_is_not_a_proof_of_life(language):
    email = reply(config=c.parse(toml(monitored_person__language=language)))
    assert "simple-dms" in email.subject
    assert not c.words("simple-dms OK") <= c.words(email.subject)
