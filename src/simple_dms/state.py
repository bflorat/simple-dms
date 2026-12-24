"""State file, atomic writes and lock. Fields: data-model.md, "State"."""

import dataclasses
import fcntl
import json
import os
import time
import types
import typing
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from simple_dms.i18n import E_, N_

VERSION = 1
STATUSES = ("disarmed", "armed", "delivering", "delivered", "failed")
DELIVERY_STATUSES = ("pending", "sending", "sent")
LOGINS = ("reading", "sending")
ERROR_CATEGORIES = ("config", "mailbox", "sending", "clock")
LOCK_TIMEOUT = 60.0


INCONSISTENT = E_("inconsistent state: {what}")
UNREADABLE = E_("the state cannot be read: {error}")


class StateError(Exception):
    """The state is missing, unreadable or inconsistent."""


class StateMissing(StateError):
    """No state has been created yet, or it was lost."""


class LockTimeout(Exception):
    """Another command kept the lock for too long."""


@dataclass(frozen=True)
class Position:
    """Last email examined in a folder."""

    uidvalidity: int
    uid: int


@dataclass(frozen=True)
class Request:
    """A status request already handled."""

    id: str
    received_at: datetime


@dataclass(frozen=True)
class Failure:
    error: str
    since: datetime


@dataclass(frozen=True)
class Delivery:
    address: str
    status: str = "pending"
    attempts: int = 0
    sent_at: datetime | None = None
    last_error: str | None = None


@dataclass(frozen=True)
class State:
    version: int = VERSION
    status: str = "disarmed"
    status_reason: str | None = None
    status_before_failure: str | None = None
    failed_files_digest: str | None = None
    armed_at: datetime | None = None
    config_digest: str | None = None
    countdown_started_at: datetime | None = None
    last_proof_at: datetime | None = None
    deadline: datetime | None = None
    alerts_sent: tuple[timedelta, ...] = ()
    first_alert_at: datetime | None = None
    last_mailbox_warning_at: datetime | None = None
    mailbox_positions: dict[str, Position] = field(default_factory=dict)
    handled_requests: tuple[Request, ...] = ()
    pending_status_at: datetime | None = None
    last_status_reply_at: datetime | None = None
    pending_confirmation_at: datetime | None = None
    pending_interruption_at: datetime | None = None
    retry_mailbox_at: datetime | None = None
    retry_sending_at: datetime | None = None
    login_refusals: int = 0
    refused_logins: tuple[str, ...] = ()
    retry_login_at: datetime | None = None
    last_check_at: datetime | None = None
    last_mailbox_success_at: datetime | None = None
    last_errors: dict[str, Failure] = field(default_factory=dict)
    deliveries: tuple[Delivery, ...] = ()


def validate(state: State) -> None:
    def require(condition: bool, what: str) -> None:
        if not condition:
            raise StateError(INCONSISTENT.format(what=what))

    require(state.version == VERSION, "version")
    require(state.status in STATUSES, "status")
    failed = state.status == "failed"
    before = state.status_before_failure
    require((before is not None) == failed, "status_before_failure")
    require((state.failed_files_digest is not None) == failed, "failed_files_digest")
    if failed:
        require(before in STATUSES and before != "failed", "status_before_failure")
        require(state.status_reason is not None, "status_reason")
    if (before or state.status) != "disarmed":
        for name in ("armed_at", "config_digest", "countdown_started_at", "deadline"):
            require(getattr(state, name) is not None, name)
    require(state.login_refusals >= 0, "login_refusals")
    waiting = state.login_refusals > 0
    require(bool(state.refused_logins) == waiting, "refused_logins")
    require((state.retry_login_at is not None) == waiting, "retry_login_at")
    require(set(state.refused_logins) <= set(LOGINS), "refused_logins")
    require(set(state.last_errors) <= set(ERROR_CATEGORIES), "last_errors")
    for delivery in state.deliveries:
        require(delivery.status in DELIVERY_STATUSES, "deliveries")
        require(delivery.attempts >= 0, "deliveries")
        require((delivery.sent_at is not None) == (delivery.status == "sent"), "deliveries")


def _encode(value: object) -> object:
    if dataclasses.is_dataclass(value):
        return {f.name: _encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, timedelta):
        return int(value.total_seconds())
    if isinstance(value, tuple):
        return [_encode(item) for item in value]
    if isinstance(value, dict):
        return {key: _encode(item) for key, item in value.items()}
    return value


def _expect(value: object, kind: type) -> typing.Any:
    if type(value) is not kind:
        raise ValueError(f"expected {kind.__name__}")
    return value


def _decode(kind: typing.Any, value: object) -> typing.Any:
    if isinstance(kind, types.UnionType):
        return None if value is None else _decode(typing.get_args(kind)[0], value)
    if typing.get_origin(kind) is tuple:
        item = typing.get_args(kind)[0]
        return tuple(_decode(item, v) for v in _expect(value, list))
    if typing.get_origin(kind) is dict:
        item = typing.get_args(kind)[1]
        return {key: _decode(item, v) for key, v in _expect(value, dict).items()}
    if dataclasses.is_dataclass(kind):
        data = _expect(value, dict)
        hints = typing.get_type_hints(kind)
        if set(data) != set(hints):
            raise ValueError(f"unexpected or missing fields in {kind.__name__}")
        return kind(**{name: _decode(hint, data[name]) for name, hint in hints.items()})
    if kind is datetime:
        moment = datetime.fromisoformat(_expect(value, str))
        if moment.tzinfo is None:
            raise ValueError("time without offset")
        return moment
    if kind is timedelta:
        return timedelta(seconds=_expect(value, int))
    return _expect(value, kind)


def write_private(path: Path, content: bytes) -> None:
    """Replace a file atomically: a reader sees the old or the new content, never a mix."""
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            remaining = memoryview(content)
            while remaining:
                remaining = remaining[os.write(descriptor, remaining) :]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.replace(temporary, path)
    except BaseException:
        with suppress(OSError):
            temporary.unlink()
        raise
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class StateStore:
    def __init__(self, directory: Path):
        self.path = directory / "state.json"

    def load(self) -> State:
        try:
            content = self.path.read_bytes()
        except FileNotFoundError as error:
            raise StateMissing(N_("no state is stored")) from error
        except OSError as error:
            raise StateError(UNREADABLE.format(error=error.strerror)) from error
        try:
            state = _decode(State, json.loads(content))
        except (ValueError, OverflowError, RecursionError) as error:
            raise StateError(N_("the state file is damaged")) from error
        validate(state)
        return state

    def save(self, state: State) -> None:
        validate(state)
        write_private(self.path, json.dumps(_encode(state), indent=1).encode())


@contextmanager
def lock(
    directory: Path,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> Iterator[None]:
    """Only one command at a time can read and change the state."""
    descriptor = os.open(directory / "lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        limit = monotonic() + LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if monotonic() >= limit:
                    raise LockTimeout from None
                sleep(0.2)
        yield
    finally:
        os.close(descriptor)
