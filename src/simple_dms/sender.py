"""SMTP sending."""

import smtplib
import ssl
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate, make_msgid
from typing import Protocol

from simple_dms.config import Config, ServiceAccount, contains
from simple_dms.events import EventLog, clean, success_event
from simple_dms.i18n import N_

TIMEOUT = 30.0


class SendError(Exception):
    """The email was not accepted by the mail server. The text is safe to display."""

    def __init__(self, text: str, logged_in: bool = False):
        super().__init__(text)
        self.logged_in = logged_in  # the login worked before the failure


class LoginRefused(SendError):
    """The mail server refused the login."""


class SendBlocked(SendError):
    """The email contains a secret, so it was not sent."""


@dataclass(frozen=True)
class Attachment:
    name: str
    content: bytes = field(repr=False)


@dataclass(frozen=True)
class Email:
    email_type: str
    role: str  # "monitored_person" or "recipient"
    to: str
    subject: str
    body: str = field(repr=False)
    reply_to: str | None = None
    attachment: Attachment | None = None


class Transport(Protocol):
    def test(self) -> None: ...

    def send(self, message: EmailMessage, to: str) -> None: ...


class SmtpTransport:
    def __init__(
        self,
        account: ServiceAccount,
        context: ssl.SSLContext | None = None,
        timeout: float = TIMEOUT,
    ):
        self.account = account
        self.context = context or ssl.create_default_context()
        self.timeout = timeout

    def test(self) -> None:
        with self._session():
            pass

    def send(self, message: EmailMessage, to: str) -> None:
        with self._session() as smtp:
            smtp.send_message(message, self.account.address, [to])

    @contextmanager
    def _session(self) -> Iterator[smtplib.SMTP]:
        smtp = None
        logged_in = False
        try:
            smtp = self._connect()
            self._login(smtp)
            logged_in = True
            yield smtp
        except smtplib.SMTPRecipientsRefused as error:
            [(code, text)] = error.recipients.values()
            text = f"{code} {text.decode(errors='replace')}"
            raise self._error(SendError, text, logged_in) from error
        except smtplib.SMTPResponseException as error:
            text = error.smtp_error
            text = text.decode(errors="replace") if isinstance(text, bytes) else text
            text = f"{error.smtp_code} {text}"
            raise self._error(SendError, text, logged_in) from error
        except (smtplib.SMTPException, OSError) as error:
            text = str(error) or type(error).__name__
            raise self._error(SendError, text, logged_in) from error
        finally:
            if smtp is not None:
                # The result is already known: an error while leaving must not change it.
                with suppress(smtplib.SMTPException, OSError):
                    smtp.quit()
                smtp.close()

    def _connect(self) -> smtplib.SMTP:
        host, port = self.account.smtp_host, self.account.smtp_port
        if self.account.smtp_security == "tls":
            return smtplib.SMTP_SSL(host, port, timeout=self.timeout, context=self.context)
        smtp = smtplib.SMTP(host, port, timeout=self.timeout)
        try:
            smtp.starttls(context=self.context)
        except BaseException:
            smtp.close()
            raise
        return smtp

    def _login(self, smtp: smtplib.SMTP) -> None:
        """Try only one mechanism: SMTP.login would repeat a refused password with others."""
        smtp.ehlo_or_helo_if_needed()
        smtp.user, smtp.password = self.account.username, self.account.password
        offered = smtp.esmtp_features.get("auth", "").upper().split()
        method = ("PLAIN", smtp.auth_plain) if "PLAIN" in offered else ("LOGIN", smtp.auth_login)
        try:
            smtp.auth(*method)
        except smtplib.SMTPResponseException as error:
            text = error.smtp_error.decode(errors="replace")
            raise self._error(LoginRefused, f"{error.smtp_code} {text}") from error

    def _error(self, kind: type[SendError], text: str, logged_in: bool = False) -> SendError:
        return kind(clean(text, self.account.transmitted_passwords), logged_in)


@dataclass(frozen=True)
class Sender:
    """Builds, checks, sends and records every email."""

    config: Config
    transport: Transport
    events: EventLog
    passphrase: str | None = field(default=None, repr=False)

    def send(self, email: Email, attempt: int | None = None) -> None:
        details = {
            "email_role": email.role,
            "email_type": email.email_type,
            "recipient": email.to if email.role == "recipient" else None,
            "attempt": attempt,
        }
        message = self._build(email)
        try:
            self._refuse_secrets(email)
            self.transport.send(message, email.to)
        except SendError as error:
            text = clean(str(error), self._secrets)
            self.events.record("send_failed", error=text, **details)
            if isinstance(error, LoginRefused):
                self.events.record("login_refused", error=text)
            raise type(error)(text, error.logged_in) from error
        self.events.record(success_event(email.email_type), **details)

    @property
    def _secrets(self) -> tuple[str, ...]:
        extra = () if self.passphrase is None else (self.passphrase,)
        return (*self.config.secrets, *extra)

    def _refuse_secrets(self, email: Email) -> None:
        for secret in self._secrets:
            if contains(email.subject, secret) or contains(email.body, secret):
                raise SendBlocked(N_("the email contains a secret and was not sent"))

    def _build(self, email: Email) -> EmailMessage:
        address = self.config.account.address
        message = EmailMessage(policy=SMTP)
        message["From"] = address
        message["To"] = email.to
        if len(message["To"].addresses) != 1:
            raise ValueError("an email has exactly one addressee")
        if email.reply_to is not None:
            message["Reply-To"] = email.reply_to
        message["Subject"] = email.subject
        message["Date"] = formatdate()
        message["Message-ID"] = make_msgid(domain=address.rpartition("@")[2])
        message["Auto-Submitted"] = "auto-generated"
        message.set_content(email.body)
        if email.attachment is not None:
            message.add_attachment(
                email.attachment.content,
                maintype="application",
                subtype="pdf",
                filename=email.attachment.name,
            )
        return message
