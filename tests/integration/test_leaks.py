"""SC-006: a complete life of the switch, then a search for its secrets in everything it wrote.

The mail servers are real ones, and they repeat the secrets in their errors, plain and as they are
transmitted. SECRET_1 and SECRET_3 may be only in the config.toml files, SECRET_2 and the message
nowhere.
"""

import json
import re
from base64 import b64encode
from email import message_from_bytes, policy
from io import BytesIO

import pytest
from pypdf import PdfReader

from fakes import World
from helpers import SECRET_1, SECRET_2, to_toml
from integration.imap_server import ImapServer
from integration.mail_tls import HOST, USER, Certificates, Inbox, smtp_server
from simple_dms.events import EVENTS
from simple_dms.mailbox import ImapMailbox
from simple_dms.sender import SmtpTransport

SECRET_3 = 'app"pass\\word-xyz'  # the characters that IMAP must escape
MESSAGE = "The key is under the third flowerpot, près du puits."
MISTYPED = "Seven green goats cross 4 rivers"
SECRETS = {
    "SECRET_1": SECRET_1,
    "SECRET_2": SECRET_2,
    "SECRET_3": SECRET_3,
    "message": "under the third flowerpot",
    "mistyped passphrase": MISTYPED,
}
QUOTED = SECRET_3.replace("\\", "\\\\").replace('"', '\\"')
TOKENS = [b64encode(t.encode()).decode() for t in (SECRET_3, f"\0{USER}\0{SECRET_3}")]
ECHO = " | ".join([SECRET_1.upper(), SECRET_3, QUOTED, *TOKENS])


def forms(secret):
    """The secret as it can be written in a file, without spaces or uppercase letters."""
    found = {secret, json.dumps(secret)[1:-1], json.dumps(json.dumps(secret)[1:-1])[1:-1]}
    found.add(to_toml({"x": secret}).removeprefix('x = "').removesuffix('"\n'))
    found |= {secret.encode().hex(), secret.encode("utf-16-be").decode("latin-1")}
    for shift in range(3):
        encoded = b64encode(b" " * shift + secret.encode()).decode()
        # Without the characters that also depend on what is before or after the secret.
        found.add(encoded[[0, 2, 3][shift] : (shift + len(secret.encode())) * 8 // 6])
    return {"".join(form.split()).lower() for form in found}


def leaks(content):
    text = "".join(content.decode("latin-1").split()).lower()
    return [name for name, secret in SECRETS.items() if any(f in text for f in forms(secret))]


@pytest.mark.parametrize("name", SECRETS)
def test_leaks_are_detected(name):
    secret = SECRETS[name]
    for form in (
        secret,
        secret.upper(),
        secret.replace(" ", "\n"),
        json.dumps({"error": secret}),
        json.dumps({"error": json.dumps(secret)}),
        secret.encode().hex(),
        *(b64encode(f"{'x' * n}{secret}yz".encode()).decode() for n in range(4)),
    ):
        assert leaks(f"abc {form} def".encode()) == [name]
    assert leaks(secret.encode("utf-16-be")) == [name]
    assert leaks(b"nothing here") == []


class Life(World):
    """A World with real mail servers, that keeps everything displayed."""

    def __init__(self, directory):
        super().__init__(directory)
        self.shown = []
        certificates = Certificates()
        self.imap = ImapServer(certificates.server_context(), USER, SECRET_3).start()
        self.inbox = Inbox()
        self.smtp = smtp_server(certificates, self.inbox, SECRET_3)
        self.smtp.start()
        self.port = self.smtp.server.sockets[0].getsockname()[1]
        context = certificates.client_context()
        real = {
            "mailbox": lambda config: ImapMailbox(config, context, timeout=5),
            "transport": lambda account: SmtpTransport(account, context, timeout=5),
        }
        for name, service in real.items():
            object.__setattr__(self.services, name, service)

    def stop(self):
        self.smtp.stop()
        self.imap.stop()

    def deploy(self, **changes):
        servers = {
            "service_account__imap_host": HOST,
            "service_account__imap_port": self.imap.port,
            "service_account__smtp_host": HOST,
            "service_account__smtp_port": self.port,
            "service_account__password": SECRET_3,
        }
        super().deploy(**(servers | changes))

    def command(self, *arguments, code=0, **options):
        result, out, err = self.run(*arguments, **options)
        self.shown += [out, err, *self.questions]
        assert result == code, (arguments, out, err)
        return out + err

    def receive(self, title="simple-dms OK", body=SECRET_1, sender="alex@example.org"):
        number = len(self.imap.folders["INBOX"].messages)
        text = f"From: {sender}\r\nSubject: {title}\r\nMessage-ID: <{number}@x>\r\n\r\n{body}\r\n"
        self.imap.deliver(text.encode(), self.clock.now)

    def emails(self):
        return [message_from_bytes(e.content, policy=policy.default) for e in self.inbox.messages]


@pytest.fixture
def life(tmp_path):
    life = Life(tmp_path)
    yield life
    life.stop()


def test_a_complete_life_leaks_nothing(life, tmp_path, capfd):
    inbox, faults = life.inbox, life.imap.faults
    message = tmp_path / "message.txt"
    message.write_text(MESSAGE)

    # On the computer of the monitored person.
    life.command("init")
    life.deploy()
    life.command("seal", str(message), secrets=[SECRET_2, MISTYPED], code=1)
    life.command("seal", str(message), secrets=[SECRET_2[:9]] * 2, code=1)
    refused = tmp_path / "refused.txt"
    refused.write_text(f"{MESSAGE} مرحبا")
    life.command("seal", str(refused), secrets=[SECRET_2] * 2, code=1)
    refused.write_bytes(MESSAGE.encode("latin-1"))
    life.command("seal", str(refused), code=1)
    refused.unlink()
    life.command("seal", str(message), secrets=[SECRET_2] * 2)
    files = {n: (life.config_dir / f"final.{n}").read_bytes() for n in ("pdf", "check")}
    life.command("rehearse", secrets=[MISTYPED], code=3)
    life.command("rehearse", secrets=[SECRET_2], code=1)
    life.command("rehearse", secrets=[SECRET_2], answers=["y"])
    inbox.recipient_reply = f"550 {ECHO} {SECRET_2}"
    assert "[redacted]" in life.command("rehearse", secrets=[SECRET_2], answers=["y"], code=1)
    inbox.recipient_reply = "250 OK"
    life.command("dry-run", "--send")
    message.unlink()

    # In the pod: arming, with every kind of refusal.
    life.environment["KUBERNETES_SERVICE_HOST"] = "10.0.0.1"
    life.command("seal", str(message), code=3)
    life.check()
    faults["LOGIN"] = f"NO {ECHO}"
    life.command("arm", answers=["y"], code=1)
    faults.clear()
    inbox.refuse_logins, inbox.login_reply = True, f"535 {ECHO}"
    life.command("arm", answers=["y"], code=1)
    life.command("dry-run", "--send", code=1)
    inbox.refuse_logins, inbox.login_reply = False, None
    life.command("arm", answers=["y"])
    life.command("dry-run", "--send")
    life.check()

    # Received emails.
    for title, body, sender in (
        ("simple-dms OK", SECRET_1, "alex@example.org"),
        ("simple-dms status", SECRET_1, "alex@example.org"),
        ("simple-dms OK", MISTYPED, "alex@example.org"),
        ("simple-dms OK", SECRET_1, "eve@example.org"),
        (f"{SECRET_1} {SECRET_3}", SECRET_1, "alex@example.org"),
    ):
        life.receive(title, body, sender)
        life.check(minutes=5)

    # Failures of the mail servers.
    for command in ("LOGIN", "EXAMINE", "UID SEARCH"):
        faults[command] = f"NO {ECHO}"
        life.receive("simple-dms status")
        life.check(days=1)
        life.command("status")
        life.command("status", "--json")
        faults.clear()
        life.check(hours=7)
    for name in ("recipient_reply", "data_reply", "login_reply"):
        life.receive("simple-dms status")
        setattr(inbox, name, f"535 {ECHO}")
        inbox.refuse_logins = name == "login_reply"
        life.check(hours=1)
        assert "[redacted]" in life.command("status")
        setattr(inbox, name, "250 OK" if name != "login_reply" else None)
        inbox.refuse_logins = False
        life.check(hours=7)
    life.command("status")

    # Changes of configuration.
    life.kube_error = "the Kubernetes API answered 403"
    life.deploy(**files, timing__countdown="13d")
    life.check(minutes=5)
    life.kube_error = None
    life.check(minutes=5)
    for changes in (
        {"timing__countdown": "0d"},
        {"recipients": None},
        {"final__subject": SECRET_1},
        {"passphrase": SECRET_2},
    ):
        life.deploy(**files, **changes)
        life.check(minutes=5)
        life.command("status")
        life.command("arm", code=3)
    life.deploy(**files, timing__countdown="12d")
    inbox.refuse_logins, inbox.login_reply = True, f"454 {ECHO}"
    life.check(minutes=5)
    life.command("status")
    inbox.refuse_logins, inbox.login_reply = False, None
    life.check(minutes=5)
    life.deploy(**files, service_account__password="wrong-password")
    life.check(minutes=5)
    assert life.state.status == "failed"
    life.command("status")
    life.deploy(**files)
    life.check(minutes=5)

    # Final delivery: interrupted by a proof of life, then complete.
    life.until_deadline()
    inbox.data_reply = f"451 {ECHO}"
    life.check()
    assert life.state.status == "delivering"
    assert "[redacted]" in life.command("status")
    inbox.data_reply = "250 OK"
    life.receive()
    life.check(minutes=5)
    life.command("status")
    life.command("arm", answers=["y"])
    life.command("disarm")
    life.command("arm", answers=["y"])
    life.until_deadline()
    life.check(hours=1)
    assert life.state.status == "delivered"
    life.command("status")
    (life.state_dir / "state.json").write_text("{")
    life.command("status", code=4)
    life.check(minutes=5)

    # Everything that was written.
    written = {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    copies = [str(d / "config.toml") for d in (life.config_dir, life.active_dir)]
    for path in copies:
        assert leaks(written.pop(path)) == ["SECRET_1", "SECRET_3"]
    written["pod"] = (life.stdout.getvalue() + life.stderr.getvalue()).encode()
    written["commands"] = "\n".join(life.shown).encode()
    written["terminal"] = "".join(capfd.readouterr()).encode()
    types = set()
    for number, email in enumerate(life.emails()):
        name = f"email {number}: {email['Subject']}"
        written[name] = inbox.messages[number].content
        written[f"{name}, headers"] = "\n".join(map(str, email.values())).encode()
        for part in email.walk():
            if not part.is_multipart():
                written[f"{name}, {part.get_content_type()}"] = part.get_payload(decode=True)
        for attached in email.iter_attachments():
            types.add(attached.get_filename())
            pdf = PdfReader(BytesIO(attached.get_content()))
            assert pdf.is_encrypted
            assert not pdf.decrypt("")
            assert pdf.decrypt(SECRET_2)
    assert types == {"message.pdf", "test.pdf"}
    assert {name: found for name, data in written.items() if (found := leaks(data))} == {}

    # The scenario really had every kind of event, except those of the storage and the clock.
    events = set(re.findall(rb'"event": "(\w+)"', written["pod"] + written["commands"]))
    events |= set(re.findall(rb'"event": "(\w+)"', written[str(life.state_dir / "events.jsonl")]))
    assert EVENTS - {event.decode() for event in events} == {"clock_error"}
