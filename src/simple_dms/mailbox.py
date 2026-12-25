"""Read-only IMAP access. Rules: research.md R4."""

import base64
import imaplib
import re
import ssl
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from simple_dms.config import Config
from simple_dms.events import REDACTED, clean
from simple_dms.i18n import N_
from simple_dms.proof import Rejected, check_body, check_headers, identifier
from simple_dms.state import Position

TIMEOUT = 30.0
MAX_HEADERS = 64 * 1024
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class MailboxError(Exception):
    """The mailbox cannot be read. The text is safe to display."""

    def __init__(self, text: str, logged_in: bool = False):
        super().__init__(text)
        self.logged_in = logged_in  # the login worked before the failure


class MailboxLoginRefused(MailboxError):
    """The mail server refused the login."""


@dataclass(frozen=True)
class Received:
    """An email that meets every condition checked without the state."""

    purpose: str  # "proof" or "status"
    received_at: datetime
    id: str
    folder: str
    uid: int


@dataclass(frozen=True)
class Rejection:
    folder: str
    uid: int
    reason: str


@dataclass(frozen=True)
class Reading:
    positions: dict[str, Position]
    received: tuple[Received, ...] = ()
    rejections: tuple[Rejection, ...] = ()


class Mailbox(Protocol):
    def read(self, positions: dict[str, Position], since: datetime, now: datetime) -> Reading: ...

    def latest(self) -> dict[str, Position]: ...

    @property
    def other_folders(self) -> tuple[str, ...]: ...


def _encode_folder(name: str) -> str:
    """Modified UTF-7, the encoding of IMAP folder names (RFC 3501, 5.1.3)."""

    def encode(match: re.Match[str]) -> str:
        if match[0] == "&":
            return "&-"
        data = base64.b64encode(match[0].encode("utf-16-be")).decode()
        return "&" + data.rstrip("=").replace("/", ",") + "-"

    return re.sub(r"&|[^ -~]+", encode, name)


def _decode_folder(name: str) -> str:
    """The opposite of _encode_folder. Raises ValueError if the name is wrongly encoded."""

    def decode(match: re.Match[str]) -> str:
        if not match[1]:
            return "&"
        data = match[1].replace(",", "/")
        padding = "=" * (-len(data) % 4)
        return base64.b64decode(data + padding, validate=True).decode("utf-16-be")

    return re.sub(r"&([^-]*)-", decode, name)


def _quote(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


class _Unexpected(Exception):
    """The server's reply cannot be understood."""


class ImapMailbox:
    def __init__(
        self, config: Config, context: ssl.SSLContext | None = None, timeout: float = TIMEOUT
    ):
        self.config = config
        self.context = context or ssl.create_default_context()
        self.timeout = timeout
        self.other_folders: tuple[str, ...] = ()  # not read; known after the first access

    def read(self, positions: dict[str, Position], since: datetime, now: datetime) -> Reading:
        """Examine the emails received after `positions`, going back to `since` at most."""
        new_positions: dict[str, Position] = {}
        received: list[Received] = []
        rejections: list[Rejection] = []
        with self._session() as imap:
            for folder in self._folders(imap):
                uidvalidity = self._open(imap, folder)
                known = positions.get(folder)
                last = known.uid if known and known.uidvalidity == uidvalidity else 0
                for uid in self._search(imap, last, since):
                    try:
                        found = self._examine(imap, folder, uidvalidity, uid, now)
                    except Rejected as rejected:
                        rejections.append(Rejection(folder, uid, rejected.reason))
                    else:
                        received += [found] if found else []
                    last = uid
                new_positions[folder] = Position(uidvalidity, last)
        return Reading(new_positions, tuple(received), tuple(rejections))

    def latest(self) -> dict[str, Position]:
        """Position of the latest email in each folder, whatever its date."""
        with self._session() as imap:
            return {
                folder: Position(self._open(imap, folder), max(self._search(imap, 0), default=0))
                for folder in self._folders(imap)
            }

    @contextmanager
    def _session(self) -> Iterator[imaplib.IMAP4_SSL]:
        account = self.config.account
        imap = None
        logged_in = False
        try:
            imap = imaplib.IMAP4_SSL(
                account.imap_host,
                account.imap_port,
                ssl_context=self.context,
                timeout=self.timeout,
            )
            try:
                imap.login(account.username, account.password)
            except imaplib.IMAP4.abort:
                raise
            except imaplib.IMAP4.error as error:
                raise MailboxLoginRefused(self._text(error)) from error
            logged_in = True
            yield imap
        except _Unexpected as error:
            text = N_("the mail server sent an unexpected reply")
            raise MailboxError(text, logged_in) from error
        except (imaplib.IMAP4.error, OSError) as error:
            raise MailboxError(self._text(error), logged_in) from error
        finally:
            if imap is not None:
                with suppress(imaplib.IMAP4.error, OSError):
                    imap.logout()
                with suppress(OSError):
                    imap.shutdown()

    def _text(self, error: Exception) -> str:
        first = error.args[0] if error.args else ""
        text = first.decode(errors="replace") if isinstance(first, bytes) else str(error)
        secrets = (*self.config.secrets, *self.config.account.transmitted_passwords)
        return clean(text or type(error).__name__, secrets)

    @staticmethod
    def _ask(result: tuple[str, list]) -> list:
        status, data = result
        if status != "OK":
            detail = data[0] if data and isinstance(data[0], bytes) else b""
            raise imaplib.IMAP4.error(detail or b"command refused")
        return data

    def _folders(self, imap: imaplib.IMAP4_SSL) -> list[str]:
        """Configured folders, and the junk folder if the server declares it."""
        names = [_encode_folder(name) for name in self.config.account.folders]
        selectable = []
        for line in self._ask(imap.list()):
            match = isinstance(line, bytes) and re.fullmatch(
                rb'\(([^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (?:"((?:[^"\\]|\\.)*)"|([^\s"]+))', line
            )
            if not match:
                continue
            attributes = match[1].lower().split()
            raw = match[3] or re.sub(rb"\\(.)", rb"\1", match[2])
            name = raw.decode("ascii", "replace")
            if name.isprintable() and b"\\junk" in attributes:
                names.append(name)
            if not {b"\\noselect", b"\\nonexistent"} & set(attributes):
                selectable.append(name)
        # INBOX is the only name that ignores case.
        names = ["INBOX" if name.upper() == "INBOX" else name for name in names]
        names = list(dict.fromkeys(names))
        others = [name for name in selectable if name not in names and name.upper() != "INBOX"]
        self.other_folders = tuple(self._displayable(others))
        return names

    def _displayable(self, names: list[str]) -> Iterator[str]:
        """Names as written in the configuration, except those that cannot be shown safely."""
        for encoded in names:
            try:
                name = _decode_folder(encoded)
            except ValueError:
                continue
            if name.isprintable() and REDACTED not in clean(name, self.config.secrets):
                yield name

    def _open(self, imap: imaplib.IMAP4_SSL, folder: str) -> int:
        self._ask(imap.select(_quote(folder), readonly=True))
        value = imap.response("UIDVALIDITY")[1][0]
        if not value or not value.isdigit():
            raise _Unexpected
        return int(value)

    def _search(
        self, imap: imaplib.IMAP4_SSL, last: int, since: datetime | None = None
    ) -> list[int]:
        criteria = ["UID", f"{last + 1}:*"]
        if since is not None:
            # The server compares dates in an unknown time zone: one more day hides nothing.
            day = since.astimezone(UTC) - timedelta(days=1)
            criteria += ["SINCE", f"{day.day:02}-{_MONTHS[day.month - 1]}-{day.year}"]
        numbers = b" ".join(line or b"" for line in self._ask(imap.uid("SEARCH", *criteria)))
        if not all(number.isdigit() for number in numbers.split()):
            raise _Unexpected
        return sorted(uid for uid in map(int, numbers.split()) if uid > last)

    def _fetch(self, imap: imaplib.IMAP4_SSL, uid: int, items: str) -> list | None:
        """None if the email no longer exists."""
        data = self._ask(imap.uid("FETCH", str(uid), items))
        return None if data == [None] else data

    def _download(
        self, imap: imaplib.IMAP4_SSL, uid: int, section: str, limit: int
    ) -> bytes | None:
        """At most `limit` + 1 bytes, whatever size the server announced."""
        data = self._fetch(imap, uid, f"(BODY.PEEK[{section}]<0.{limit + 1}>)")
        if data is None:
            return None
        for item in data:
            if isinstance(item, tuple):
                return item[1]
        raise _Unexpected

    def _examine(
        self, imap: imaplib.IMAP4_SSL, folder: str, uidvalidity: int, uid: int, now: datetime
    ) -> Received | None:
        summary = self._fetch(imap, uid, "(RFC822.SIZE INTERNALDATE)")
        if summary is None:
            return None
        text = b" ".join(item for item in summary if isinstance(item, bytes))
        size = re.search(rb"RFC822\.SIZE (\d+)", text)
        date = re.search(rb'INTERNALDATE "([^"]+)"', text)
        if not size or not date:
            raise _Unexpected
        received_at = min(_parse_date(date[1]), now)
        if int(size[1]) > self.config.max_email_size:
            raise Rejected("too_large")
        headers = self._download(imap, uid, "HEADER", MAX_HEADERS)
        if headers is None:
            return None
        if len(headers) > MAX_HEADERS:
            raise Rejected("headers_too_large")
        purpose = check_headers(headers, self.config)
        content = self._download(imap, uid, "", self.config.max_email_size)
        if content is None:
            return None
        if len(content) > self.config.max_email_size:
            raise Rejected("too_large")
        check_body(content, self.config)
        return Received(
            purpose,
            received_at,
            identifier(headers, folder, uidvalidity, uid),
            folder,
            uid,
        )


def _parse_date(value: bytes) -> datetime:
    """INTERNALDATE, for example "01-Jan-2027 12:00:00 +0100"."""
    match = re.fullmatch(rb"\s?(\d{1,2})-(\w{3})-(\d{4}) (\d\d:\d\d:\d\d) ([+-]\d{4})", value)
    try:
        if match is None:
            raise ValueError
        month = _MONTHS.index(match[2].decode().capitalize()) + 1
        time, zone = match[4].decode(), match[5].decode()
        return datetime.strptime(
            f"{int(match[3]):04}-{month:02}-{int(match[1]):02} {time} {zone}",
            "%Y-%m-%d %H:%M:%S %z",
        )
    except ValueError as error:
        raise _Unexpected from error
