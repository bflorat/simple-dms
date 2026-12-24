"""Mailbox warning: contracts/emails.md."""

from datetime import timedelta

import pytest

from helpers import SECRET_1, SECRET_3, START, toml
from simple_dms import config as c
from simple_dms import messages
from simple_dms.i18n import LANGUAGES

CONFIG = c.parse(toml())
RETRY = START + timedelta(minutes=10)


def test_an_unreachable_mailbox():
    email = messages.warning(CONFIG, "connection timed out", START, None)
    assert (email.email_type, email.role) == ("warning", "monitored_person")
    assert email.to == "alex@example.org"
    assert "2027-01-01T13:00:00+01:00" in email.body
    assert "connection timed out" in email.body
    assert "on hold" in email.body
    assert "password" not in email.body
    assert email.reply_to is None


def test_a_refused_login():
    body = messages.warning(CONFIG, "[AUTHENTICATIONFAILED]", START, RETRY).body
    assert "[AUTHENTICATIONFAILED]" in body
    assert "on hold" in body
    assert "password" in body
    assert "2027-01-01T13:10:00+01:00" in body


@pytest.mark.parametrize("error", [f"bad {SECRET_1}", f"bad {SECRET_3}", "bad BLUE  Horse"])
def test_the_error_is_redacted(error):
    """Otherwise, the email would be blocked and nobody would be warned."""
    email = messages.warning(CONFIG, error, START, RETRY)
    assert "[redacted]" in email.body
    for secret in (SECRET_1, SECRET_3):
        assert not c.contains(email.body, secret)


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_title_is_not_a_proof_of_life(language):
    config = c.parse(toml(monitored_person__language=language))
    email = messages.warning(config, "error", START, RETRY)
    assert "simple-dms" in email.subject
    assert not c.words(config.proof_subject) <= c.words(email.subject)
