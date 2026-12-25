"""Controllable clock, in-memory mailbox and mail transport, and a complete installation."""

import io
import json
from datetime import timedelta
from email import message_from_bytes, policy

from helpers import SECRET_2, START, toml
from simple_dms import sealed
from simple_dms.active import Services
from simple_dms.check import Checker
from simple_dms.cli import main
from simple_dms.events import EventLog
from simple_dms.kube import KubeError
from simple_dms.mailbox import MailboxError, MailboxLoginRefused, Reading, Received
from simple_dms.sender import LoginRefused, SendError
from simple_dms.state import Position, StateStore

PDF = b"%PDF-1.7 fake encrypted message"


class FakeClock:
    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, **duration):
        self.now += timedelta(**duration)


class FakeMailbox:
    """Holds emails already recognized by proof.py. `error` makes every access fail."""

    def __init__(self, clock):
        self.clock = clock
        self.emails = []
        self.error = None
        self.error_after_login = False
        self.refused_passwords = set()
        self.logins = 0
        self.searches = []
        self.read_folders = ("INBOX",)
        self.other_folders = ()

    def __call__(self, config):
        self.password = config.account.password
        return self

    def _login(self):
        self.logins += 1
        if self.error:
            raise MailboxError(self.error, logged_in=self.error_after_login)
        if self.password in self.refused_passwords:
            raise MailboxLoginRefused("refused")

    def receive(self, purpose="proof", at=None):
        uid = len(self.emails) + 1
        self.emails.append(Received(purpose, at or self.clock(), f"id{uid}", "INBOX", uid))

    def read(self, positions, since, now):
        self._login()
        self.searches.append(since)
        last = positions["INBOX"].uid if "INBOX" in positions else 0
        found = tuple(email for email in self.emails if email.uid > last)
        return Reading(self._positions(), found)

    def latest(self):
        self._login()
        return self._positions()

    def _positions(self):
        return {name: Position(1, len(self.emails)) for name in self.read_folders}


class FakeTransport:
    """Records sent emails. `errors` maps an address, or "*", to an error text."""

    def __init__(self):
        self.sent = []
        self.errors = {}
        self.refused_passwords = set()
        self.logins = 0
        self.on_send = lambda to: None

    def __call__(self, account):
        self.password = account.password
        return self

    def test(self):
        self.logins += 1
        if self.password in self.refused_passwords:
            raise LoginRefused("refused")
        if "*" in self.errors:
            raise SendError(self.errors["*"])

    def send(self, message, to):
        self.on_send(to)
        self.test()
        if to in self.errors:
            raise SendError(self.errors[to], logged_in=True)
        self.sent.append((to, message_from_bytes(message.as_bytes(), policy=policy.default)))


class World:
    """A pod with its volumes, mail servers and Kubernetes API."""

    def __init__(self, directory):
        self.clock = FakeClock()
        self.mailbox = FakeMailbox(self.clock)
        self.mail = FakeTransport()
        self.config_dir = directory / "config"
        self.active_dir = directory / "active"
        self.state_dir = directory / "state"
        for path in (self.config_dir, self.active_dir, self.state_dir):
            path.mkdir()
        self.kube_error = None
        self.kube_delayed = False
        self.saves = 0
        self.answers = []
        self.questions = []
        self.secrets = []
        self.terminal = True
        self.environment = {}
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        self.services = Services(
            config_dir=self.config_dir,
            active_dir=self.active_dir,
            state_dir=self.state_dir,
            clock=self.clock,
            mailbox=self.mailbox,
            transport=self.mail,
            save_copy=self._save_copy,
        )
        self.restart()

    # Kubernetes

    def _save_copy(self, files):
        self.saves += 1
        if self.kube_error:
            raise KubeError(self.kube_error)
        self.saved = dict(files)
        if not self.kube_delayed:
            self.refresh_copy()

    def refresh_copy(self):
        for name, content in self.saved.items():
            (self.active_dir / name).write_bytes(content)

    def deploy(self, pdf=PDF, check=None, raw=None, **changes):
        """Deploy K8S_1. This restarts the pod."""
        content = toml(**changes) if raw is None else raw
        files = {
            "config.toml": content,
            "final.pdf": pdf,
            "final.check": check or sealed.create_check(pdf or PDF, SECRET_2),
        }
        if check is None and pdf == PDF:
            files["final.check"] = _CHECK
        for name, data in files.items():
            path = self.config_dir / name
            path.unlink(missing_ok=True)
            if data is not None:
                path.write_bytes(data)
                path.chmod(0o640)
        self.restart()

    def restart(self):
        self.events = EventLog(self.clock, self.state_dir / "events.jsonl", io.StringIO())
        self.events.stdout = self.stdout
        self.events.stderr = self.stderr
        self.checker = Checker(self.services, self.events)

    # Commands

    def check(self, **duration):
        self.clock.advance(**duration)
        return self.checker.run()

    def run(self, *arguments, answers=(), secrets=()):
        """Run a command; returns its exit code, output and errors."""
        self.answers, self.secrets = list(answers), list(secrets)
        self.questions = []
        out, err = io.StringIO(), io.StringIO()
        code = main(
            list(arguments),
            services=self.services,
            environment=self.environment,
            stdout=out,
            stderr=err,
            ask=self._ask,
            ask_secret=self._ask_secret,
            is_terminal=lambda: self.terminal,
        )
        return code, out.getvalue(), err.getvalue()

    def _ask(self, question):
        self.questions.append(question)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def _ask_secret(self, question):
        self.questions.append(question)
        return self.secrets.pop(0)

    def arm(self, **changes):
        self.deploy(**changes)
        code, out, err = self.run("arm", answers=["y", "y", "y"])
        assert code == 0, err
        self.check()
        self.mail.sent.clear()
        return out

    # Observations

    @property
    def state(self):
        return StateStore(self.state_dir).load()

    def change_state(self, **changes):
        from dataclasses import replace

        StateStore(self.state_dir).save(replace(self.state, **changes))

    @property
    def record(self):
        return json.loads((self.state_dir / "active.json").read_text())

    def logged(self, name=None):
        lines = (self.state_dir / "events.jsonl").read_text().splitlines()
        events = [json.loads(line) for line in lines]
        return [event for event in events if name in (None, event["event"])]

    def titles(self, to="alex@example.org"):
        return [message["Subject"] for address, message in self.mail.sent if address == to]

    def finals(self):
        """Addresses that were sent the final email, in order."""
        return [
            address
            for address, message in self.mail.sent
            if any(a.get_filename() == "message.pdf" for a in message.iter_attachments())
        ]

    def body(self, index=-1):
        return self.mail.sent[index][1].get_body().get_content().replace("\r\n", "\n")

    def until_deadline(self):
        """Advance to the deadline, checking twice a day so that every alert is sent."""
        while self.clock.now < self.state.deadline:
            step = min(timedelta(hours=12), self.state.deadline - self.clock.now)
            self.clock.now += step
            if self.clock.now < self.state.deadline:
                self.check()


sealed.SCRYPT_N = 2**10
_CHECK = sealed.create_check(PDF, SECRET_2)
sealed.SCRYPT_N = 2**17
