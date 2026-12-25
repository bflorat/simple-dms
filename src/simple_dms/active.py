"""Applies configuration changes and keeps the last valid one. Rules: data-model.md, "Active
configuration"."""

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from simple_dms import engine, messages
from simple_dms.config import Config, ConfigError, Problem, ServiceAccount, changed_settings, parse
from simple_dms.events import EventLog, clean
from simple_dms.i18n import E_, N_, sent_texts
from simple_dms.kube import KubeError
from simple_dms.mailbox import Mailbox, MailboxError, MailboxLoginRefused
from simple_dms.sealed import SealedError, verify_checksum
from simple_dms.sender import Email, LoginRefused, Sender, SendError, Transport
from simple_dms.state import Failure, State, StateStore, write_private

NAMES = ("config.toml", "final.pdf", "final.check")
UNUSABLE_DELAY = timedelta(minutes=2)
NO_USABLE_FILES = N_("no usable configuration files were found")
NO_RECIPIENTS = N_("at least one recipient is required")
LOGIN_REFUSED = N_("the mail server refused the login of the new configuration")
DAMAGED = E_("the encrypted message is damaged: {error}")
NOT_TESTED = E_("the new configuration could not be tested: {error}")
NOT_SAVED = E_("the last valid configuration could not be saved: {error}")
REJECTED = N_("the latest configuration was rejected")


@dataclass(frozen=True)
class Services:
    """Everything outside the program. Tests replace it."""

    config_dir: Path
    active_dir: Path
    state_dir: Path
    clock: Callable[[], datetime]
    mailbox: Callable[[Config], Mailbox]
    transport: Callable[[ServiceAccount], Transport]
    save_copy: Callable[[Mapping[str, bytes]], None]


@dataclass(frozen=True)
class Files:
    """The three configuration files; None for each one that cannot be read."""

    contents: tuple[bytes | None, ...]

    @classmethod
    def read(cls, directory: Path) -> "Files":
        def content(name: str) -> bytes | None:
            try:
                return (directory / name).read_bytes()
            except OSError:
                return None

        return cls(tuple(content(name) for name in NAMES))

    @property
    def digest(self) -> str:
        parts = [None if c is None else hashlib.sha256(c).hexdigest() for c in self.contents]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    def as_dict(self) -> dict[str, bytes]:
        return {n: c for n, c in zip(NAMES, self.contents, strict=True) if c is not None}


@dataclass(frozen=True)
class Loaded:
    """A valid configuration."""

    config: Config
    files: Files
    digest: str

    @property
    def pdf(self) -> bytes:
        return self.files.as_dict()["final.pdf"]

    @property
    def check(self) -> bytes:
        return self.files.as_dict()["final.check"]


@dataclass(frozen=True)
class Record:
    """active.json: only digests, never any content."""

    active_digest: str | None = None
    rejected_digest: str | None = None
    notified_digest: str | None = None


def validate(files: Files, recipients_required: bool) -> Loaded:
    """Every check that needs no network. Raises ConfigError."""
    content, pdf, check = files.contents
    missing = N_("this file is missing or cannot be read")
    if content is None:
        raise ConfigError([Problem(missing, setting="config.toml")])
    config = parse(content, sent_texts())
    problems = [
        Problem(missing, setting=name)
        for name, data in (("final.pdf", pdf), ("final.check", check))
        if data is None
    ]
    if pdf is not None and check is not None:
        try:
            verify_checksum(pdf, check)
        except SealedError as error:
            problems.append(Problem(DAMAGED, {"error": error}, "final.pdf, final.check"))
    if recipients_required and not config.recipients:
        problems.append(Problem(NO_RECIPIENTS, setting="recipients"))
    if problems:
        raise ConfigError(problems)
    return Loaded(config, files, files.digest)


def with_error(state: State, category: str, error: str | None, now: datetime) -> State:
    """Set or clear an unresolved error. The same error keeps the time it was first seen."""
    errors = dict(state.last_errors)
    known = errors.pop(category, None)
    if error is not None:
        errors[category] = known if known and known.error == error else Failure(error, now)
    return replace(state, last_errors=errors)


class ActiveConfiguration:
    def __init__(self, services: Services, store: StateStore, events: EventLog):
        self.services = services
        self.store = store
        self.events = events
        self.path = services.state_dir / "active.json"
        self._cache: Loaded | None = None
        # Kept only in memory: a restart just tries again at once.
        self._retry_validation: tuple[str, datetime] | None = None
        self._retry_copy_at: datetime | None = None
        self._saved_digest: str | None = None
        self._copy_error: str | None = None
        self._changes: tuple[str, tuple[str, ...] | None] | None = None

    # Record

    def record(self) -> Record:
        """A missing or damaged record is rebuilt: the files are then validated again."""
        try:
            data = json.loads(self.path.read_bytes())
            record = Record(**data)
        except (OSError, ValueError, TypeError):
            return Record()
        valid = all(value is None or isinstance(value, str) for value in vars(record).values())
        return record if valid else Record()

    def _save_record(self, record: Record) -> None:
        write_private(self.path, json.dumps(vars(record)).encode())

    # Current configuration

    def current(self, user: Files | None = None) -> Loaded | None:
        """The configuration in use, from K8S_1 or K8S_2."""
        digest = self.record().active_digest
        user = user or Files.read(self.services.config_dir)
        for files in (user, Files.read(self.services.active_dir)):
            if digest is None or files.digest != digest:
                continue
            if self._cache is None or self._cache.digest != digest:
                try:
                    self._cache = validate(files, recipients_required=False)
                except ConfigError:  # valid only for a previous version of the tool
                    return None
                self.events.add_secrets(self._cache.config.secrets)
            return self._cache
        return None

    # Changes

    def unchanged(self, state: State) -> bool:
        """Whether the files that made the switch fail are still the ones deployed."""
        return Files.read(self.services.config_dir).digest == state.failed_files_digest

    def update(
        self, state: State | None, readable: bool, now: datetime
    ) -> tuple[State | None, Loaded | None]:
        """Process the files deployed by the user. Returns the new state, already saved if it
        changed, and the configuration to use."""
        user = Files.read(self.services.config_dir)
        record = self.record()
        error: str | None = None
        pending = False
        failed = state is not None and state.status == "failed"
        if failed or user.digest not in (record.active_digest, record.rejected_digest):
            state, error, pending = self._process(user, state, readable, now)
            if state is not None and state.status == "failed":
                return state, None
        elif user.digest == record.active_digest and record.rejected_digest is not None:
            # The previous files are back: they were already notified.
            self._save_record(Record(record.active_digest, None, record.active_digest))
        elif user.digest == record.rejected_digest:
            known = state.last_errors.get("config") if state else None
            error = known.error if known and known.error != NO_USABLE_FILES else REJECTED

        loaded = self.current(user)
        if state is None:
            if loaded is not None:
                self._keep_copy(user, loaded, now)
            return None, loaded
        if loaded is None and not pending:
            return self._no_usable_files(state, user, now), None
        if loaded is not None:
            error = self._keep_copy(user, loaded, now) or error
            if state.status == "armed" and state.config_digest != loaded.digest:
                start = self.services.clock()
                state = engine.restart(state, loaded.config.timing, start)
                state = replace(state, config_digest=loaded.digest)
                self.store.save(state)
        return with_error(state, "config", error, now), loaded

    def _process(
        self, user: Files, state: State | None, readable: bool, now: datetime
    ) -> tuple[State | None, str | None, bool]:
        """Validate new files. Returns the state, the error and whether to try again later."""
        if self._retry_validation is not None:
            digest, retry_at = self._retry_validation
            if digest == user.digest and now < retry_at:
                known = state.last_errors.get("config") if state else None
                return state, known.error if known else None, True
        self._retry_validation = None
        status = (state.status_before_failure or state.status) if state else None
        try:
            new = validate(user, not readable or status in ("armed", "delivering"))
        except ConfigError as error:
            return self._reject(user, state, str(error), now), str(error), False
        self.events.add_secrets(new.config.secrets)
        try:
            self.services.mailbox(new.config).latest()
            self.services.transport(new.config.account).test()
        except (MailboxLoginRefused, LoginRefused) as error:
            self.events.record("login_refused", error=str(error))
            return self._refuse(user, state, now), LOGIN_REFUSED, False
        except (MailboxError, SendError) as error:
            reading = isinstance(error, MailboxError)
            self.events.record("mailbox_failed" if reading else "send_failed", error=str(error))
            self._retry_validation = (user.digest, now + new.config.timing.retry_interval)
            text = clean(str(error), new.config.secrets)
            return state, NOT_TESTED.format(error=text), True
        return self._accept(new, state), None, False

    def _reject(self, user: Files, state: State | None, error: str, now: datetime) -> State | None:
        self.events.record("config_error", error=error)
        if state is not None and state.status == "failed":
            state = replace(state, failed_files_digest=user.digest, status_reason=error)
            state = with_error(state, "config", error, now)
            self.store.save(state)
        else:
            self._save_record(replace(self.record(), rejected_digest=user.digest))
        return state

    def _refuse(self, user: Files, state: State | None, now: datetime) -> State | None:
        """The mail server refused the login: warn once, then do nothing more."""
        already_failed = state is not None and state.status == "failed"
        previous = self.current(user)
        self.events.record("config_error", error=LOGIN_REFUSED)
        if state is not None:
            state = self._fail(state, user, LOGIN_REFUSED, now)
        # Saved before the attempt, so that an interruption does not repeat it.
        self._save_record(
            replace(self.record(), rejected_digest=user.digest, notified_digest=user.digest)
        )
        if previous is not None and not already_failed:
            self._send(previous.config, messages.config_error(previous.config, (), "login_refused"))
        return state

    def _fail(self, state: State, user: Files, reason: str, now: datetime) -> State:
        before = state.status_before_failure or state.status
        state = replace(
            state,
            status="failed",
            status_reason=reason,
            status_before_failure=before,
            failed_files_digest=user.digest,
        )
        state = with_error(state, "config", reason, now)
        self.store.save(state)
        self.events.record("switch_failed", error=reason)
        return state

    def _accept(self, new: Loaded, state: State | None) -> State | None:
        self._remember_changes(new)
        self.activate(new)
        self.events.record("config_applied")
        if state is None:
            return None
        # Reading and sending have just been tested.
        state = replace(
            state,
            retry_mailbox_at=None,
            retry_sending_at=None,
            login_refusals=0,
            refused_logins=(),
            retry_login_at=None,
        )
        if state.status_before_failure is not None:
            state = replace(
                state,
                status=state.status_before_failure,
                status_reason=N_("a valid configuration was deployed"),
                status_before_failure=None,
                failed_files_digest=None,
            )
            if state.status == "armed":
                start = self.services.clock()
                state = engine.restart(state, new.config.timing, start)
                state = replace(state, config_digest=new.digest)
            self.store.save(state)
        return state

    def activate(self, new: Loaded) -> None:
        """Use these files from now on. The monitored person still has to be told."""
        record = self.record()
        notified = record.notified_digest
        if record.active_digest != new.digest or notified == record.rejected_digest:
            notified = None
        self._save_record(Record(new.digest, None, notified))
        self._cache = new

    def _remember_changes(self, new: Loaded) -> None:
        previous = None
        active = Files.read(self.services.active_dir)
        if active.digest == self.record().active_digest:
            previous = active.as_dict()
        elif self._cache is not None:
            previous = self._cache.files.as_dict()
        changed = None
        if previous is not None:
            current = new.files.as_dict()
            changed = changed_settings(previous["config.toml"], current["config.toml"])
            if previous["final.pdf"] != current["final.pdf"]:
                changed += ("final.pdf",)
        self._changes = (new.digest, changed)

    # Copy in K8S_2

    def _keep_copy(self, user: Files, loaded: Loaded, now: datetime) -> str | None:
        """Save the files in use in K8S_2, unless it already has them. Returns the error."""
        if (
            user.digest != loaded.digest
            or self._saved_digest == loaded.digest
            or Files.read(self.services.active_dir).digest == loaded.digest
        ):
            return None
        if self._retry_copy_at is not None and now < self._retry_copy_at:
            return self._copy_error
        self._copy_error = self.save_copy(loaded)
        if self._copy_error is None:
            self._retry_copy_at = None
            return None
        self.events.record("config_error", error=self._copy_error)
        self._retry_copy_at = now + loaded.config.timing.retry_interval
        return self._copy_error

    def save_copy(self, loaded: Loaded) -> str | None:
        try:
            self.services.save_copy(loaded.files.as_dict())
        except KubeError as error:
            return NOT_SAVED.format(error=error)
        self._saved_digest = loaded.digest
        return None

    # No usable files

    def _no_usable_files(self, state: State, user: Files, now: datetime) -> State:
        known = state.last_errors.get("config")
        if known and known.error == NO_USABLE_FILES and now - known.since >= UNUSABLE_DELAY:
            return self._fail(state, user, NO_USABLE_FILES, now)
        self.events.record("config_error", error=NO_USABLE_FILES)
        state = with_error(state, "config", NO_USABLE_FILES, now)
        state = replace(state, last_check_at=now)
        self.store.save(state)
        return state

    # Notification

    def notification(self, state: State | None, loaded: Loaded) -> Email | None:
        """The email about the latest change, if the monitored person was not told yet."""
        record = self.record()
        latest = record.rejected_digest or record.active_digest
        if latest == record.notified_digest:
            return None
        if record.rejected_digest is None:
            known = self._changes is not None and self._changes[0] == loaded.digest
            changed = self._changes[1] if known and self._changes else None
            return messages.config_applied(loaded.config, state, changed)
        armed = state is None or state.status in ("armed", "delivering")
        settings, kind = (), "invalid"
        try:
            validate(Files.read(self.services.config_dir), recipients_required=armed)
        except ConfigError as error:
            settings = tuple(error.settings)
            if any(problem.text == NO_RECIPIENTS for problem in error.problems):
                kind = "no_recipients"
        return messages.config_error(loaded.config, settings, kind)

    def notified(self) -> None:
        record = self.record()
        latest = record.rejected_digest or record.active_digest
        self._save_record(replace(record, notified_digest=latest))

    def forget_rejection(self) -> None:
        """Validate the rejected files again at the next check."""
        record = self.record()
        if record.rejected_digest is not None:
            self._save_record(replace(record, rejected_digest=None))

    def _send(self, config: Config, email: Email) -> bool:
        transport = self.services.transport(config.account)
        try:
            Sender(config, transport, self.events).send(email)
        except SendError:
            return False
        return True
