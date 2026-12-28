"""Configuration loading and validation. Rules: contracts/configuration.md."""

import re
import tomllib
import unicodedata
from base64 import b64encode
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from simple_dms.i18n import E_, LANGUAGES, N_, Message, translator

DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
MINUTE = timedelta(minutes=1)
LONGEST = 36500 * DAY  # keeps every date computation in range
KIB = 1024
MIB = 1024 * KIB

CHOICES = E_("choose one of: {choices}")
TOO_LONG = E_("this text has more than {limit} characters")
CONTAINS_SECRET = E_("this text contains the secret of {setting}")
_UNITS = {"s": timedelta(seconds=1), "m": MINUTE, "h": HOUR, "d": DAY}
_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*")
_MISSING = object()


@dataclass(frozen=True)
class Problem(Message):
    setting: str = ""


class ConfigError(Exception):
    def __init__(self, problems: list[Problem]):
        self.problems = problems
        t = translator("en")
        super().__init__("; ".join(f"{p.setting}: {t.message(p)}" for p in problems))

    @property
    def settings(self) -> list[str]:
        return [problem.setting for problem in self.problems]


@dataclass(frozen=True)
class ServiceAccount:
    address: str
    username: str
    password: str = field(repr=False)
    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    smtp_security: str
    folders: tuple[str, ...]

    @property
    def transmitted_passwords(self) -> tuple[str, ...]:
        """SECRET_3 as it is sent to the mail servers, which can repeat it in their errors."""
        quoted = self.password.replace("\\", "\\\\").replace('"', '\\"')  # IMAP
        tokens = (self.password, f"\0{self.username}\0{self.password}")  # SMTP
        return (self.password, quoted, *(b64encode(t.encode()).decode() for t in tokens))


@dataclass(frozen=True)
class MonitoredPerson:
    name: str
    address: str
    language: str
    timezone: str
    secret: str = field(repr=False)


@dataclass(frozen=True)
class Recipient:
    address: str
    language: str = "en"
    note: str | None = None


@dataclass(frozen=True)
class Timing:
    countdown: timedelta = 14 * DAY
    alerts: tuple[timedelta, ...] = (5 * DAY, 4 * DAY, 3 * DAY, 2 * DAY, DAY)
    minimum_notice: timedelta = DAY
    check_interval: timedelta = 5 * MINUTE
    retry_interval: timedelta = 5 * MINUTE
    max_retry_interval: timedelta = 6 * HOUR
    mailbox_warning_interval: timedelta = DAY
    mailbox_search_period: timedelta = 2 * DAY


@dataclass(frozen=True)
class Config:
    account: ServiceAccount
    person: MonitoredPerson
    recipients: tuple[Recipient, ...] = ()
    timing: Timing = field(default_factory=Timing)
    final_subject: str | None = None
    extra_fonts: tuple[str, ...] = ()
    max_email_size: int = 5 * MIB
    proof_subject: str = "simple-dms OK"
    status_subject: str = "simple-dms status"
    status_reply_interval: timedelta = 5 * MINUTE

    @property
    def secrets(self) -> tuple[str, str]:
        """SECRET_1 and SECRET_3."""
        return self.person.secret, self.account.password

    @property
    def user_texts(self) -> list[tuple[str, str]]:
        """Each user-supplied text that emails can show, with the name of its setting."""
        texts = [
            ("service_account.address", self.account.address),
            ("monitored_person.name", self.person.name),
            ("monitored_person.address", self.person.address),
            ("proof_of_life.subject", self.proof_subject),
            ("status_request.subject", self.status_subject),
        ]
        if self.final_subject is not None:
            texts.append(("final.subject", self.final_subject))
        for number, recipient in enumerate(self.recipients, 1):
            texts.append((f"recipients[{number}].address", recipient.address))
            if recipient.note is not None:
                texts.append((f"recipients[{number}].note", recipient.note))
        return texts


def normalize(text: str) -> str:
    """Form used to look for secrets: ignores case, whitespace and Unicode variants."""
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def contains(text: str, secret: str) -> bool:
    return normalize(secret) in normalize(text)


def words(title: str) -> set[str]:
    return set(re.findall(r"\w+(?:-\w+)*", unicodedata.normalize("NFKC", title).casefold()))


def has_control_characters(text: str) -> bool:
    return any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in text)


def parse_duration(text: object) -> timedelta | None:
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]{1,12}[smhd]", text):
        return None
    number = int(text[:-1])
    if not 0 < number * _UNITS[text[-1]].total_seconds() <= LONGEST.total_seconds():
        return None
    return number * _UNITS[text[-1]]


def format_duration(duration: timedelta) -> str:
    """In the notation of the configuration, exactly, with the largest possible unit."""
    seconds = int(duration.total_seconds())
    for unit in "dhm":
        size = int(_UNITS[unit].total_seconds())
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


class _Reader:
    """Reads one table, records every problem, and gives a usable value even after one."""

    def __init__(self, data: Mapping, prefix: str, problems: list[Problem]):
        self.data = dict(data)
        self.prefix = prefix
        self.problems = problems

    def problem(self, key: str, text: str, **values: object) -> None:
        self.problems.append(Problem(text, values, f"{self.prefix}{key}"))

    def table(self, key: str, required: bool = False) -> "_Reader | None":
        value = self.data.pop(key, _MISSING)
        if value is _MISSING and not required:
            value = {}
        if not isinstance(value, dict):
            self.problem(key, N_("this section is missing or invalid"))
            return None
        return _Reader(value, f"{self.prefix}{key}.", self.problems)

    def text(self, key: str, default: object = _MISSING, lines: bool = False) -> str:
        value = self.data.pop(key, default)
        if value is _MISSING:
            self.problem(key, N_("this setting is required"))
            return ""
        if value is None:
            return value
        if not isinstance(value, str) or not value.strip():
            self.problem(key, N_("this setting must be a text that is not empty"))
            return ""
        checked = value.replace("\r\n", "\n") if lines else value
        if has_control_characters(checked.replace("\n", "") if lines else checked):
            self.problem(key, N_("line breaks and control characters are not allowed"))
            return ""
        return checked

    def ascii(self, key: str) -> str:
        value = self.text(key)
        if not value.isascii():
            self.problem(key, N_("accented letters and special characters are not allowed"))
        return value

    def address(self, key: str) -> str:
        value = self.text(key)
        if value and not _ADDRESS.fullmatch(value):
            self.problem(key, N_("this is not a valid email address"))
        return value

    def choice(self, key: str, choices: tuple[str, ...], default: object = _MISSING) -> str:
        value = self.text(key, default)
        if value and value not in choices:
            self.problem(key, CHOICES, choices=", ".join(choices))
        return value

    def port(self, key: str) -> int:
        value = self.data.pop(key, None)
        if type(value) is not int or not 1 <= value <= 65535:
            self.problem(key, N_("this must be a port number from 1 to 65535"))
            return 0
        return value

    def texts(self, key: str, default: tuple[str, ...], empty: bool) -> tuple[str, ...]:
        value = self.data.pop(key, default)
        if (
            not isinstance(value, list | tuple)
            or not (value or empty)
            or not all(
                isinstance(v, str) and v.strip() and not has_control_characters(v) for v in value
            )
        ):
            self.problem(key, N_("this must be a list of valid texts"))
            return default
        return tuple(value)

    def duration(self, key: str, default: timedelta) -> timedelta | None:
        if key not in self.data:
            return default
        value = parse_duration(self.data.pop(key))
        if value is None:
            self.problem(key, N_('this must be a duration such as "30s", "5m", "24h" or "14d"'))
        return value

    def finish(self) -> None:
        for key in self.data:
            if key == "passphrase":
                self.problem(
                    key,
                    N_("the passphrase must never be in the configuration: keep it in your vault"),
                )
            else:
                self.problem(key, N_("this setting is unknown"))


def _account(root: _Reader) -> ServiceAccount | None:
    section = root.table("service_account", required=True)
    if section is None:
        return None
    account = ServiceAccount(
        address=section.address("address"),
        username=section.ascii("username"),
        password=section.ascii("password"),
        imap_host=section.ascii("imap_host"),
        imap_port=section.port("imap_port"),
        smtp_host=section.ascii("smtp_host"),
        smtp_port=section.port("smtp_port"),
        smtp_security=section.choice("smtp_security", ("tls", "starttls")),
        folders=section.texts("folders", ("INBOX",), empty=False),
    )
    section.finish()
    return account


def _person(root: _Reader) -> MonitoredPerson | None:
    section = root.table("monitored_person", required=True)
    if section is None:
        return None
    person = MonitoredPerson(
        name=section.text("name"),
        address=section.address("address"),
        language=section.choice("language", LANGUAGES, "en"),
        timezone=section.text("timezone", "UTC"),
        secret=section.text("secret"),
    )
    if person.timezone:
        try:
            ZoneInfo(person.timezone)
        except (KeyError, ValueError, OSError):
            section.problem("timezone", N_("this is not a valid time zone name"))
    compact = "".join(person.secret.split())
    if person.secret and (len(compact) < 6 or sum(c.isalpha() for c in compact) < 4):
        section.problem(
            "secret", N_("use at least 6 characters without spaces, including at least 4 letters")
        )
    section.finish()
    return person


def _recipients(root: _Reader) -> tuple[Recipient, ...]:
    value = root.data.pop("recipients", [])
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        root.problem("recipients", N_("this section is missing or invalid"))
        return ()
    recipients = []
    known = set()
    for number, item in enumerate(value, 1):
        section = _Reader(item, f"recipients[{number}].", root.problems)
        recipient = Recipient(
            address=section.address("address"),
            language=section.choice("language", LANGUAGES, "en"),
            note=section.text("note", None, lines=True),
        )
        if recipient.note is not None and len(recipient.note) > 1000:
            section.problem("note", TOO_LONG, limit=1000)
        if recipient.address and recipient.address.lower() in known:
            section.problem("address", N_("this address is already used by another recipient"))
        known.add(recipient.address.lower())
        section.finish()
        recipients.append(recipient)
    return tuple(recipients)


def _timing(root: _Reader) -> Timing:
    defaults = Timing()
    section = root.table("timing")
    if section is None:
        return defaults
    raw_alerts = section.data.pop("alerts", None)
    values = {
        name: section.duration(name, getattr(defaults, name))
        for name in Timing.__dataclass_fields__
        if name != "alerts"
    }
    section.finish()
    alerts = defaults.alerts
    if raw_alerts is not None:
        parsed = [parse_duration(v) for v in raw_alerts] if isinstance(raw_alerts, list) else []
        if not parsed or None in parsed or len(set(parsed)) != len(parsed):
            section.problem("alerts", N_("this must be a list of different durations"))
            return defaults
        alerts = tuple(sorted(parsed, reverse=True))
    if None in values.values():
        return defaults
    timing = Timing(alerts=alerts, **values)
    too_long = N_("this must be shorter than the countdown")
    if alerts[0] >= timing.countdown:
        section.problem("alerts", too_long)
    for name in ("minimum_notice", "check_interval", "retry_interval", "max_retry_interval"):
        if values[name] >= timing.countdown:
            section.problem(name, too_long)
            if name == "retry_interval":
                return timing
    if timing.max_retry_interval < timing.retry_interval:
        section.problem("max_retry_interval", N_("this must not be shorter than retry_interval"))
    return timing


def _max_email_size(root: _Reader) -> int:
    default = Config.max_email_size
    section = root.table("mailbox")
    if section is None:
        return default
    value = section.data.pop("max_email_size", "5MiB")
    section.finish()
    match = re.fullmatch(r"([0-9]{1,9})(KiB|MiB)", value) if isinstance(value, str) else None
    size = int(match[1]) * (KIB if match[2] == "KiB" else MIB) if match else 0
    if not 100 * KIB <= size <= 20 * MIB:
        section.problem("max_email_size", N_('this must be a size from "100KiB" to "20MiB"'))
        return default
    return size


def _titles(root: _Reader) -> tuple[str, str, timedelta]:
    proof_title, status_title = Config.proof_subject, Config.status_subject
    interval = Config.status_reply_interval
    if section := root.table("proof_of_life"):
        proof_title = section.text("subject", proof_title)
        if proof_title and not words(proof_title):
            section.problem("subject", N_("this title must contain at least one word"))
            proof_title = ""
        section.finish()
    if section := root.table("status_request"):
        status_title = section.text("subject", status_title).strip()
        if status_title and not words(status_title):
            section.problem("subject", N_("this title must contain at least one word"))
            status_title = ""
        interval = section.duration("minimum_reply_interval", interval) or interval
        if proof_title and status_title and words(proof_title) <= words(status_title):
            section.problem(
                "subject", N_("this title must not contain all the words of proof_of_life.subject")
            )
        section.finish()
    return proof_title, status_title, interval


def _final(root: _Reader) -> tuple[str | None, tuple[str, ...]]:
    section = root.table("final")
    if section is None:
        return None, ()
    subject = section.text("subject", None)
    if subject is not None and len(subject) > 150:
        section.problem("subject", TOO_LONG, limit=150)
    fonts = section.texts("extra_fonts", (), empty=True)
    section.finish()
    return subject, fonts


def _check_together(config: Config, texts: Iterable[str], problems: list[Problem]) -> None:
    others = {config.person.address.lower(), *(r.address.lower() for r in config.recipients)}
    service = config.account.address.lower()
    if service == config.person.address.lower():
        problems.append(
            Problem(
                N_("the service account and the monitored person need different addresses"),
                setting="service_account.address",
            )
        )
    elif service in others:
        for number, recipient in enumerate(config.recipients, 1):
            if recipient.address.lower() == service:
                problems.append(
                    Problem(
                        N_("a recipient cannot use the address of the service account"),
                        setting=f"recipients[{number}].address",
                    )
                )
    tool_text = {normalize(text) for text in texts}
    for setting, secret in (
        ("monitored_person.secret", config.person.secret),
        ("service_account.password", config.account.password),
    ):
        wanted = normalize(secret)
        if any(wanted in text for text in tool_text):
            problems.append(
                Problem(
                    N_("this secret appears in a text sent by simple-dms: choose another one"),
                    setting=setting,
                )
            )
        for name, text in config.user_texts:
            if wanted in normalize(text):
                problems.append(
                    Problem(
                        CONTAINS_SECRET,
                        {"setting": setting},
                        name,
                    )
                )


def parse(content: bytes, texts: Iterable[str] = ()) -> Config:
    """Validate config.toml. `texts` are the texts that emails can contain."""
    try:
        data = tomllib.loads(content.decode())
    except ValueError as error:
        raise ConfigError(
            [Problem(N_("the file cannot be read"), setting="config.toml")]
        ) from error
    problems: list[Problem] = []
    root = _Reader(data, "", problems)
    account = _account(root)
    person = _person(root)
    recipients = _recipients(root)
    timing = _timing(root)
    proof_subject, status_subject, interval = _titles(root)
    final_subject, fonts = _final(root)
    size = _max_email_size(root)
    root.finish()
    if problems or account is None or person is None:
        raise ConfigError(problems)
    config = Config(
        account=account,
        person=person,
        recipients=recipients,
        timing=timing,
        final_subject=final_subject,
        extra_fonts=fonts,
        max_email_size=size,
        proof_subject=proof_subject,
        status_subject=status_subject,
        status_reply_interval=interval,
    )
    _check_together(config, texts, problems)
    if problems:
        raise ConfigError(problems)
    return config


def changed_settings(old: bytes, new: bytes) -> tuple[str, ...]:
    """Names of the settings that differ between two valid files, without their values."""

    def settings(content: bytes) -> dict[str, object]:
        found = {}
        for section, value in tomllib.loads(content.decode()).items():
            if isinstance(value, dict):
                found |= {f"{section}.{key}": item for key, item in value.items()}
            else:
                found[section] = value
        return found

    before, after = settings(old), settings(new)
    names = before.keys() | after.keys()
    return tuple(sorted(name for name in names if before.get(name) != after.get(name)))


def exposed_files(paths: Iterable[Path]) -> list[Path]:
    """Files that users outside their owner and group can read or change."""
    return [path for path in paths if path.exists() and path.stat().st_mode & 0o007]


def passphrase_problems(
    passphrase: str, config: Config, texts: Iterable[str] = ()
) -> list[Message]:
    """Every rule that SECRET_2 breaks. The messages never contain it."""
    found = []
    if len(passphrase) < 16:
        found.append(Message(N_("the passphrase needs at least {count} characters"), {"count": 16}))
    if len(passphrase) > 127:
        found.append(Message(N_("the passphrase has more than {count} characters"), {"count": 127}))
    if any(not " " <= c <= "~" for c in passphrase):
        found.append(
            Message(N_("the passphrase cannot contain accented letters or special symbols"))
        )
    if len(set(passphrase)) < 8:
        found.append(
            Message(N_("the passphrase needs at least {count} different characters"), {"count": 8})
        )
    categories = {
        "lower" if c.islower() else "upper" if c.isupper() else "digit" if c.isdigit() else "other"
        for c in passphrase
    }
    if len(categories) < 3:
        found.append(
            Message(
                N_(
                    "the passphrase needs at least three of: lowercase letters, uppercase letters, "
                    "digits, other characters"
                )
            )
        )
    folded = passphrase.casefold()
    if config.person.name.casefold() in folded:
        found.append(Message(N_("the passphrase contains the name of the monitored person")))
    addresses = [
        config.account.address,
        config.person.address,
        *(recipient.address for recipient in config.recipients),
    ]
    if any(address.casefold() in folded for address in addresses):
        found.append(Message(N_("the passphrase contains a configured email address")))
    if any(contains(passphrase, s) or contains(s, passphrase) for s in config.secrets):
        found.append(Message(N_("the passphrase and another secret contain each other")))
    if any(contains(text, passphrase) for text in texts):
        found.append(Message(N_("the passphrase appears in a text sent by simple-dms")))
    found += [
        Message(N_("the passphrase appears in the setting {setting}"), {"setting": setting})
        for setting, text in config.user_texts
        if contains(text, passphrase)
    ]
    return found
