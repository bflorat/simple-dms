"""Proof-of-life confirmation and "Delivery interrupted" emails: contracts/emails.md."""

from dataclasses import replace
from datetime import timedelta

import pytest

from helpers import SECRET_1, START, toml
from simple_dms import config as c
from simple_dms import engine, messages
from simple_dms.i18n import LANGUAGES
from simple_dms.state import Delivery, State


@pytest.fixture
def config():
    return c.parse(toml())


@pytest.fixture
def state(config):
    return engine.restart(
        State(status="armed", armed_at=START, config_digest="d"), config.timing, START
    )


def test_the_confirmation(config, state):
    email = messages.confirmation(config, state, START - timedelta(hours=1))
    assert (email.email_type, email.to) == ("confirmation", "alex@example.org")
    assert "simple-dms" in email.subject
    assert "2027-01-01T12:00:00+01:00" in email.body  # reception
    assert "2027-01-15T13:00:00+01:00" in email.body  # deadline
    assert "2027-01-10T13:00:00+01:00" in email.body  # first alert
    assert "did not send" in email.body
    assert "monitored_person.secret" in email.body
    assert SECRET_1 not in email.body


def test_a_confirmation_once_every_alert_was_sent(config, state):
    state = replace(state, alerts_sent=config.timing.alerts)
    assert "2027-01-10" not in messages.confirmation(config, state, START).body


def test_the_interruption_names_the_contacted_recipients(config, state):
    state = replace(
        state,
        status="disarmed",
        deliveries=(
            Delivery("sam@example.org", "sent", 1, START),
            Delivery("kim@example.org", "sending", 1),
            Delivery("lee@example.org", "pending", 1, None, "refused"),
            Delivery("pat@example.org"),
        ),
    )
    email = messages.interruption(config, state)
    assert email.email_type == "interruption"
    sent, maybe = email.body.split("may have")
    assert "sam@example.org" in sent
    assert "kim@example.org" in maybe
    for address in ("lee@example.org", "pat@example.org"):
        assert address not in email.body
    assert "disarmed" in email.body


def test_an_interruption_before_any_recipient_was_contacted(config, state):
    state = replace(state, status="disarmed", deliveries=(Delivery("sam@example.org"),))
    body = messages.interruption(config, state).body
    assert "No recipient" in body
    assert "@" not in body


@pytest.mark.parametrize("language", LANGUAGES)
def test_only_alerts_have_the_proof_of_life_title(state, language):
    config = c.parse(toml(monitored_person__language=language))
    for email in (
        messages.confirmation(config, state, START),
        messages.interruption(config, replace(state, status="disarmed")),
    ):
        assert not c.words(config.proof_subject) <= c.words(email.subject)
        assert "simple-dms" in email.subject
