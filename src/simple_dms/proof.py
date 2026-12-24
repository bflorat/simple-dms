"""Decides whether a received email is a proof of life or a status request.

Received emails are untrusted: their content is only compared with expected values. It is never
executed, copied or logged. Rules: research.md R4.
"""

import hashlib
import unicodedata
from collections.abc import Iterator
from email import message_from_bytes
from email.message import EmailMessage
from email.policy import default
from html.parser import HTMLParser

from simple_dms.config import Config, contains, words

MAX_PARTS = 100
REASONS = frozenset(
    {
        "too_large",
        "headers_too_large",
        "too_many_parts",
        "malformed",
        "automatic",
        "sender",
        "title",
        "secret",
        "before_arming",
        "not_armed",
        "already_counted",
        "unsupported",
    }
)


class Rejected(Exception):
    """The email is ignored. `reason` is a fixed text that contains nothing from the email."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _parse(raw: bytes) -> EmailMessage:
    message = message_from_bytes(raw, policy=default)
    if not isinstance(message, EmailMessage):  # pragma: no cover - guaranteed by the policy
        raise TypeError
    return message


def _is_automatic(message: EmailMessage) -> bool:
    def value(name: str) -> str:
        return str(message.get(name, "")).strip().lower()

    return_path = message.get("Return-Path")
    return (
        value("Auto-Submitted").split(";")[0].strip() not in ("", "no")
        or (return_path is not None and "".join(str(return_path).split()) == "<>")
        or message.get_content_type() == "multipart/report"
        or value("Precedence") in ("auto_reply", "bulk", "junk")
        or "X-Autoreply" in message
    )


def _is_from(message: EmailMessage, address: str) -> bool:
    headers = message.get_all("From", [])
    senders = [sender.addr_spec for header in headers for sender in header.addresses]
    # Only ASCII: other letters can become the same ones once in lowercase.
    return (
        len(headers) == len(senders) == 1
        and senders[0].isascii()
        and senders[0].lower() == address.lower()
    )


def _purpose(message: EmailMessage, config: Config) -> str | None:
    titles = message.get_all("Subject", [])
    if len(titles) != 1:
        return None
    title = str(titles[0])
    if _simplified(title) == _simplified(config.status_subject):
        return "status"
    return "proof" if words(config.proof_subject) <= words(title) else None


def _simplified(title: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", title).casefold().split())


def check_headers(raw: bytes, config: Config) -> str:
    """Return "proof" or "status" from the headers alone, or raise Rejected."""
    try:
        message = _parse(raw)
        automatic = _is_automatic(message)
        expected_sender = _is_from(message, config.person.address)
        purpose = _purpose(message, config)
    except Exception as error:  # the parser can fail in many ways on hostile emails
        raise Rejected("malformed") from error
    if automatic:
        raise Rejected("automatic")
    if not expected_sender:
        raise Rejected("sender")
    if purpose is None:
        raise Rejected("title")
    return purpose


class _VisibleText(HTMLParser):
    """Keeps only the text. Links, images, scripts, styles and comments are ignored."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: object) -> None:
        self._hidden += tag in ("script", "style")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._hidden:
            self._hidden -= 1

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.text.append(data)


def _texts(message: EmailMessage) -> Iterator[str]:
    waiting = [message]
    examined = 0
    while waiting:
        part = waiting.pop()
        examined += 1
        if examined > MAX_PARTS:
            raise Rejected("too_many_parts")
        if part.get_content_disposition() == "attachment" or part.get_filename():
            continue
        if part.get_content_maintype() == "multipart":
            waiting += [item for item in part.iter_parts() if isinstance(item, EmailMessage)]
        elif part.get_content_type() in ("text/plain", "text/html"):
            yield _text(part)


def _text(part: EmailMessage) -> str:
    content = part.get_payload(decode=True) or b""
    try:
        text = content.decode(part.get_content_charset("utf-8"), "replace")
    except LookupError:
        text = content.decode("utf-8", "replace")
    if part.get_content_type() == "text/plain":
        return text
    parser = _VisibleText()
    parser.feed(text)
    parser.close()
    return "".join(parser.text)


def check_body(raw: bytes, config: Config) -> None:
    """Raise Rejected unless a text of the email contains SECRET_1."""
    try:
        found = any([contains(text, config.person.secret) for text in _texts(_parse(raw))])
    except Rejected:
        raise
    except Exception as error:
        raise Rejected("malformed") from error
    if not found:
        raise Rejected("secret")


def identifier(raw_headers: bytes, folder: str, uidvalidity: int, uid: int) -> str:
    """Recognizes an email already handled, even if it is moved to another folder."""
    try:
        message_id = str(_parse(raw_headers).get("Message-ID", "")).strip()
    except Exception:  # an unusual identifier must not prevent the email from being used
        message_id = ""
    source = message_id or f"{folder}\n{uidvalidity}\n{uid}"
    return hashlib.sha256(source.encode("utf-8", "replace")).hexdigest()
