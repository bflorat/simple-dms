"""Recipient rehearsal: a test PDF that opens like the final message. See research.md R8."""

import secrets
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

from simple_dms import messages, sealed
from simple_dms.config import Config, Recipient
from simple_dms.events import EventLog
from simple_dms.i18n import sent, translator
from simple_dms.sender import LoginRefused, Sender, SendError, Transport

# Without the name of the monitored person, which the PDF may not be able to display.
EXPLANATION = sent(
    """This is a test of simple-dms. You opened this file correctly.

Code: {code}

Give this code to the person who asked you to do this test. They will then know that you can open \
the message that may be sent to you one day.

Keep the passphrase: you will need it again.
"""
)


def new_code() -> str:
    return f"{secrets.randbelow(10**6):06}"


def _explanation(language: str, code: str, fonts: Sequence[Path]) -> str:
    """In English if the PDF cannot display the recipient's language."""
    text = translator(language)(EXPLANATION, code=code)
    if sealed.refused_characters(text, fonts):
        return translator("en")(EXPLANATION, code=code)
    return text


def send(
    config: Config,
    recipients: Iterable[Recipient],
    passphrase: str,
    code: str,
    transport: Transport,
    events: EventLog,
    fonts: Sequence[Path] = (),
) -> Iterator[tuple[str, str | None]]:
    """After each send, gives the address and the error, if any. Nothing is retried."""
    events.add_secrets((*config.secrets, passphrase))
    sender = Sender(config, transport, events, passphrase)
    refused: str | None = None
    for recipient in recipients:
        error = refused
        if refused is None:
            text = _explanation(recipient.language, code, fonts)
            pdf = sealed.create_pdf(text, passphrase, fonts)
            try:
                sender.send(messages.rehearsal(config, recipient, pdf))
            except SendError as failure:
                error = str(failure)
                if isinstance(failure, LoginRefused):
                    refused = error  # the others would be refused too
        yield recipient.address, error
