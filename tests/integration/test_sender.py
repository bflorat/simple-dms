import io
import json
import socket
from dataclasses import replace
from email import message_from_bytes, policy

import pytest

from helpers import SECRET_1, SECRET_2, SECRET_3, START, toml
from integration.mail_tls import HOST, Certificates, Inbox, smtp_server
from simple_dms import config as c
from simple_dms.events import EventLog
from simple_dms.sender import (
    Attachment,
    Email,
    LoginRefused,
    SendBlocked,
    Sender,
    SendError,
    SmtpTransport,
)


@pytest.fixture(scope="module")
def certificates():
    return Certificates()


def email(**changes):
    values = {
        "email_type": "alert",
        "role": "monitored_person",
        "to": "alex@example.org",
        "subject": "[simple-dms] OK? 3 days left",
        "body": "Please answer.\n",
    }
    return Email(**(values | changes))


class Setup:
    def __init__(self, certificates, security="tls", password=SECRET_3, trusted=True):
        self.inbox = Inbox()
        self.server = smtp_server(certificates, self.inbox, SECRET_3, security)
        self.server.start()
        port = self.server.server.sockets[0].getsockname()[1]
        self.config = c.parse(
            toml(
                service_account__smtp_host=HOST,
                service_account__smtp_port=port,
                service_account__smtp_security=security,
                service_account__password=password,
            )
        )
        context = certificates.client_context() if trusted else None
        self.transport = SmtpTransport(self.config.account, context=context, timeout=2)
        self.errors = io.StringIO()
        self.output = io.StringIO()
        events = EventLog(lambda: START, None, self.output, self.errors, (SECRET_1, SECRET_3))
        self.sender = Sender(self.config, self.transport, events)

    def received(self):
        return [message_from_bytes(e.content, policy=policy.default) for e in self.inbox.messages]


@pytest.fixture
def start(certificates):
    started = []

    def factory(**options):
        started.append(Setup(certificates, **options))
        return started[-1]

    yield factory
    for setup in started:
        setup.server.stop()


@pytest.mark.parametrize("security", ["tls", "starttls"])
def test_an_email_is_sent_over_verified_tls(start, security):
    setup = start(security=security)
    pdf = Attachment("message.pdf", b"%PDF-1.7 test")
    setup.sender.send(email(subject="Été 日本", body="Où ?\n", attachment=pdf))
    [message] = setup.received()
    assert message["From"] == "switch@example.org"
    assert message["To"] == "alex@example.org"
    assert message["Subject"] == "Été 日本"
    assert message["Auto-Submitted"] == "auto-generated"
    assert message["Message-ID"].endswith("@example.org>")
    assert message["Date"]
    assert message["Reply-To"] is None
    assert message.get_body().get_content().splitlines() == ["Où ?"]
    [attached] = message.iter_attachments()
    assert attached.get_filename() == "message.pdf"
    assert attached.get_content_type() == "application/pdf"
    assert attached.get_content() == b"%PDF-1.7 test"
    assert json.loads(setup.output.getvalue())["event"] == "alert_sent"


def test_message_ids_are_unique_and_reply_to_is_set(start):
    setup = start()
    setup.sender.send(email(reply_to="alex@example.org"))
    setup.sender.send(email())
    first, second = setup.received()
    assert first["Message-ID"] != second["Message-ID"]
    assert first["Reply-To"] == "alex@example.org"


def test_one_addressee_per_email(start):
    setup = start()
    setup.sender.send(email(to="sam@example.org", role="recipient", email_type="final"))
    [envelope] = setup.inbox.messages
    assert envelope.rcpt_tos == ["sam@example.org"]
    assert json.loads(setup.output.getvalue())["recipient"] == "sam@example.org"
    with pytest.raises(ValueError):
        setup.sender.send(email(to="sam@example.org, kim@example.org"))


def test_an_unknown_certificate_is_refused(start):
    setup = start(trusted=False)
    with pytest.raises(SendError) as error:
        setup.sender.send(email())
    assert not isinstance(error.value, LoginRefused)
    assert not error.value.logged_in
    assert setup.inbox.messages == []
    assert json.loads(setup.errors.getvalue())["event"] == "send_failed"


def test_starttls_is_required(start, certificates):
    setup = start(security="starttls")
    plain = smtp_server(certificates, Inbox(), SECRET_3, "starttls")
    plain.SMTP_kwargs["tls_context"] = None
    plain.SMTP_kwargs["require_starttls"] = False
    plain.start()
    try:
        port = plain.server.sockets[0].getsockname()[1]
        account = replace(setup.config.account, smtp_port=port)
        with pytest.raises(SendError):
            SmtpTransport(account, timeout=2).test()
    finally:
        plain.stop()


def test_a_refused_login_is_distinguished(start):
    setup = start(password="wrong-password")
    with pytest.raises(LoginRefused) as error:
        setup.sender.send(email())
    assert not error.value.logged_in
    events = [json.loads(line) for line in setup.errors.getvalue().splitlines()]
    assert [event["event"] for event in events] == ["send_failed", "login_refused"]
    with pytest.raises(LoginRefused):
        setup.transport.test()


def test_the_connection_can_be_tested_without_sending(start):
    setup = start()
    setup.transport.test()
    assert setup.inbox.messages == []


@pytest.mark.parametrize("step", ["data_reply", "recipient_reply"])
def test_a_refused_email_is_a_failure(start, step):
    setup = start()
    setattr(setup.inbox, step, f"550 no {SECRET_1}\x1b[2J {'x' * 400}")
    with pytest.raises(SendError) as error:
        setup.sender.send(email())
    assert error.value.logged_in
    assert setup.inbox.messages == []
    logged = setup.errors.getvalue()
    for text in (logged, str(error.value)):
        assert SECRET_1 not in text
        assert "\x1b" not in text
        assert len(text) < 700


def test_a_silent_server_times_out(start):
    setup = start()
    with socket.create_server(("127.0.0.1", 0)) as silent:
        account = replace(setup.config.account, smtp_port=silent.getsockname()[1])
        with pytest.raises(SendError):
            SmtpTransport(account, timeout=0.2).test()


def test_an_unreachable_server_is_a_failure(start):
    setup = start()
    with socket.create_server(("127.0.0.1", 0)) as closed:
        port = closed.getsockname()[1]
    with pytest.raises(SendError):
        SmtpTransport(replace(setup.config.account, smtp_port=port), timeout=1).test()


@pytest.mark.parametrize(
    "changes",
    [
        {"subject": "Hello\r\nBcc: eve@example.org"},
        {"to": "sam@example.org\nBcc: eve@example.org"},
        {"reply_to": "a@example.org\r\nX: y"},
    ],
)
def test_line_breaks_in_headers_are_refused(start, changes):
    setup = start()
    with pytest.raises(ValueError):
        setup.sender.send(email(**changes))
    assert setup.inbox.messages == []


@pytest.mark.parametrize("secret", [SECRET_1, "BLUE\nhorse", "bluehorse", SECRET_3])
@pytest.mark.parametrize("place", ["subject", "body"])
def test_texts_containing_secrets_are_blocked(start, secret, place):
    if place == "subject" and "\n" in secret:
        secret = secret.replace("\n", " ")
    setup = start()
    with pytest.raises(SendBlocked):
        setup.sender.send(email(**{place: f"Hint: {secret}."}))
    assert setup.inbox.messages == []
    assert secret not in setup.errors.getvalue()
    assert json.loads(setup.errors.getvalue())["event"] == "send_failed"


def test_secret_2_is_checked_when_it_is_known(start):
    setup = start()
    setup.sender.send(email(body=SECRET_2))
    sender = replace(setup.sender, passphrase=SECRET_2)
    with pytest.raises(SendBlocked):
        sender.send(email(body=SECRET_2))
    assert len(setup.inbox.messages) == 1
