"""Configuration emails: contracts/emails.md."""

from dataclasses import replace

import pytest

from helpers import SECRET_1, START, toml
from simple_dms import config as c
from simple_dms import engine, messages
from simple_dms.i18n import LANGUAGES
from simple_dms.state import State

CONFIG = c.parse(toml())
STATE = engine.restart(
    State(status="armed", armed_at=START, config_digest="d"), CONFIG.timing, START
)


def test_an_applied_change_while_armed():
    email = messages.config_applied(CONFIG, STATE, ("timing.countdown", "final.pdf"))
    assert email.email_type == "config_applied"
    assert email.to == "alex@example.org"
    for text in (
        "timing.countdown", "final.pdf", "countdown has restarted", "2027-01-15T13:00:00+01:00",
        "timing.countdown: 14d", "timing.alerts: 5d, 4d, 3d, 2d, 1d", "timing.check_interval: 5m",
        "armed",
    ):  # fmt: skip
        assert text in email.body
    assert "recipient" not in email.body


@pytest.mark.parametrize("state", [None, State(), replace(STATE, status="delivered")])
def test_an_applied_change_without_countdown(state):
    body = messages.config_applied(CONFIG, state, ("recipients",)).body
    assert "restarted" not in body
    assert "2027-01-15" not in body


def test_the_status_is_shown():
    assert "disarmed" in messages.config_applied(CONFIG, State(), ()).body
    assert "never been armed" in messages.config_applied(CONFIG, None, ()).body
    delivering = replace(STATE, status="delivering")
    assert "being sent" in messages.config_applied(CONFIG, delivering, ()).body


def test_unknown_changes_are_explained():
    assert "not available" in messages.config_applied(CONFIG, STATE, None).body


def test_missing_recipients_are_reported():
    config = c.parse(toml(recipients=None))
    assert "No recipient" in messages.config_applied(config, State(), ()).body


def test_a_rejected_change():
    email = messages.config_error(CONFIG, ("timing.countdown",), "invalid")
    assert email.email_type == "config_error"
    assert "timing.countdown" in email.body
    assert "previous configuration" in email.body
    assert "disarm" not in email.body


def test_all_recipients_removed():
    body = messages.config_error(CONFIG, ("recipients",), "no_recipients").body
    assert "previous recipients will still receive" in body
    assert "disarm" in body


def test_a_refused_login():
    body = messages.config_error(CONFIG, (), "login_refused").body
    for text in ("failed", "will not be sent", "password", "simple-dms arm"):
        assert text in body
    assert "stays in use" not in body


def test_no_value_is_shown():
    secret = "monitored_person.secret"
    for email in (
        messages.config_applied(CONFIG, STATE, (secret,)),
        messages.config_error(CONFIG, (secret,), "invalid"),
    ):
        assert secret in email.body
        assert SECRET_1 not in email.body


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_titles_are_not_proofs_of_life(language):
    config = c.parse(toml(monitored_person__language=language))
    kinds = ("invalid", "no_recipients", "login_refused")
    emails = [messages.config_error(config, (), kind) for kind in kinds]
    for email in [*emails, messages.config_applied(config, STATE, ())]:
        assert "simple-dms" in email.subject
        assert not c.words(config.proof_subject) <= c.words(email.subject)


def test_changed_settings():
    old = toml()
    assert c.changed_settings(old, old) == ()
    new = toml(
        timing__countdown="10d",
        monitored_person__secret="green horse",
        recipients=[{"address": "sam@example.org", "language": "en"}],
    )
    assert c.changed_settings(old, new) == (
        "monitored_person.secret",
        "recipients",
        "timing.countdown",
    )
