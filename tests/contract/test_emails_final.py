"""Alert and final emails: contracts/emails.md."""

from dataclasses import replace
from datetime import timedelta

import pytest

from helpers import SECRET_1, START, toml
from simple_dms import config as c
from simple_dms import engine, messages
from simple_dms.i18n import LANGUAGES
from simple_dms.state import State

NOW = START + timedelta(days=11)


def armed(config):
    return engine.restart(
        State(status="armed", armed_at=START, config_digest="d"), config.timing, START
    )


def alert(**changes):
    config = c.parse(toml(**changes))
    return messages.alert(config, armed(config), NOW)


def final(number=0, **changes):
    config = c.parse(toml(**changes))
    return messages.final(config, config.recipients[number], b"%PDF")


def test_the_alert_says_what_to_do():
    email = alert()
    assert email.email_type == "alert"
    assert email.role == "monitored_person"
    assert email.to == "alex@example.org"
    assert email.subject == "[simple-dms] OK? 3 days left"
    assert "2027-01-15T13:00:00+01:00" in email.body
    assert "3 days" in email.body
    assert "simple-dms OK" in email.body
    assert "secret" in email.body
    assert SECRET_1 not in email.body
    assert "switch@example.org" in email.body
    assert email.attachment is None


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("title", ["simple-dms OK", "Alive & well", "simple-dms", "Tout VA bien"])
def test_a_reply_to_an_alert_has_the_right_title(language, title):
    email = alert(
        monitored_person__language=language,
        proof_of_life__subject=title,
        status_request__subject="How is it?",
    )
    assert c.words(title) <= c.words(f"Re: {email.subject}")
    assert "simple-dms" in email.subject
    assert title in email.body


def test_an_overdue_alert_has_no_negative_time():
    config = c.parse(toml())
    late = messages.alert(config, armed(config), START + timedelta(days=20))
    assert "less than a minute" in late.body
    assert "-" not in late.subject.replace("simple-dms", "")


def test_the_final_email():
    email = final()
    assert email.email_type == "final"
    assert email.role == "recipient"
    assert email.to == "sam@example.org"
    assert email.subject == "A message from Alex"
    assert email.attachment.name == "message.pdf"
    assert email.attachment.content == b"%PDF"
    for text in ("Alex", "passphrase", "PDF reader", "browser", "capital letters and spaces"):
        assert text in email.body
    for text in ("kim@example.org", "SECRET", "died", "dead", "Note from"):
        assert text not in email.body


def test_the_configured_title_is_sent_exactly_as_written():
    title = "À lire : un MESSAGE d'Alex {name} %s"
    assert final(final__subject=title).subject == title


def test_each_note_is_shown_only_to_its_recipient():
    note = "It is in the {blue} envelope.\nSecond   line %d"
    recipients = [
        {"address": "sam@example.org", "note": note},
        {"address": "kim@example.org"},
    ]
    first, second = (final(n, recipients=recipients) for n in (0, 1))
    assert f"Note from Alex:\n{note}" in first.body
    assert first.body.index("PDF reader") < first.body.index("Note from Alex")
    assert "envelope" not in second.body


def test_names_with_braces_are_not_interpreted():
    assert "{0} Alex {x}" in final(monitored_person__name="{0} Alex {x}").body


def test_emails_never_quote_their_secrets():
    config = c.parse(toml())
    for email in (messages.alert(config, armed(config), NOW), final()):
        for secret in config.secrets:
            assert not c.contains(email.body + email.subject, secret)


def test_the_status_of_the_state_does_not_matter_for_the_text():
    config = c.parse(toml())
    state = replace(armed(config), alerts_sent=config.timing.alerts)
    assert messages.alert(config, state, NOW).subject == alert().subject
