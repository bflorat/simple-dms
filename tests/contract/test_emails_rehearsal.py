"""Recipient rehearsal email: contracts/emails.md."""

import pytest

from helpers import SECRET_1, toml
from simple_dms import config as c
from simple_dms import messages
from simple_dms.i18n import LANGUAGES


def rehearsal(number=0, **changes):
    config = c.parse(toml(**changes))
    return messages.rehearsal(config, config.recipients[number], b"%PDF")


def test_the_email_is_clearly_a_test():
    email = rehearsal()
    assert (email.email_type, email.role, email.to) == (
        "rehearsal", "recipient", "sam@example.org",
    )  # fmt: skip
    assert "simple-dms" in email.subject
    assert "[TEST]" in email.subject
    assert email.reply_to == "alex@example.org"
    assert (email.attachment.name, email.attachment.content) == ("test.pdf", b"%PDF")
    for text in ("This is a test", "Alex is fine", "6-digit code", "Reply to this email"):
        assert text in email.body
    for text in ("kim@example.org", SECRET_1, "Note from"):
        assert text not in email.body


def test_the_instructions_are_those_of_the_final_email():
    config = c.parse(toml())
    final = messages.final(config, config.recipients[0], b"").body
    instructions = final[final.index("The message is protected") :]
    assert instructions in rehearsal().body


def test_each_note_is_shown_only_to_its_recipient():
    note = "It is in the {blue} envelope.\nSecond   line %d"
    recipients = [{"address": "sam@example.org", "note": note}, {"address": "kim@example.org"}]
    first, second = (rehearsal(n, recipients=recipients).body for n in (0, 1))
    assert f"Note from Alex:\n{note}" in first
    assert first.index("PDF reader") < first.index("Note from Alex")
    assert "envelope" not in second


def test_the_configured_title_is_only_for_the_final_email():
    assert "Farewell" not in rehearsal(final__subject="Farewell").subject


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_title_in_every_language(language):
    email = rehearsal(recipients=[{"address": "sam@example.org", "language": language}])
    assert "simple-dms" in email.subject
    assert not c.words("simple-dms OK") <= c.words(email.subject)
