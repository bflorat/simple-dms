"""Command line. Behavior and exit codes: contracts/cli.md."""

import argparse
import getpass
import io
import json
import os
import signal
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from importlib import resources
from importlib.metadata import version
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import TextIO

from simple_dms import engine, messages, rehearsal, sealed
from simple_dms.active import (
    ActiveConfiguration,
    Files,
    Loaded,
    Services,
    validate,
)
from simple_dms.check import BAD_CONFIGURATION, BAD_STATE, FAILED, LOCKED, OK, Checker
from simple_dms.config import (
    Config,
    ConfigError,
    Recipient,
    exposed_files,
    parse,
    passphrase_problems,
)
from simple_dms.events import EventLog, clean
from simple_dms.i18n import (
    N_,
    Translator,
    format_time,
    sent_texts,
    system_language,
    translator,
)
from simple_dms.kube import SecretWriter
from simple_dms.loop import repeat
from simple_dms.mailbox import ImapMailbox, MailboxError
from simple_dms.sender import Email, Sender, SendError, SmtpTransport
from simple_dms.state import (
    LockTimeout,
    State,
    StateError,
    StateMissing,
    StateStore,
    lock,
    write_private,
)

AS_NEEDED = N_("as soon as it is needed")
NO_JUNK_FOLDER = N_(
    "Warning: only INBOX is read, because the mail server does not identify its junk folder. A "
    "proof of life classified as spam would be missed. Add that folder to service_account.folders."
)


def create_private(path: Path, content: bytes) -> None:
    """Create a file readable only by its owner. Fails if it exists."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as file:
        file.write(content)


def create_directory(path: Path, source: Traversable) -> None:
    """Copy a directory of the package that contains only files. Fails if it exists."""
    path.mkdir()
    for file in source.iterdir():
        create_private(path / file.name, file.read_bytes())


class Stop(Exception):
    """Ends a command with an exit code, after an optional error message."""

    def __init__(self, code: int, *lines: str):
        super().__init__(code)
        self.code = code
        self.lines = lines


def default_services(environment: Mapping[str, str]) -> Services:
    def directory(name: str, default: str) -> Path:
        return Path(environment.get(f"SIMPLE_DMS_{name}_DIR", default))

    return Services(
        config_dir=directory("CONFIG", "/etc/simple-dms"),
        active_dir=directory("ACTIVE", "/etc/simple-dms-active"),
        state_dir=directory("STATE", "/var/lib/simple-dms"),
        clock=lambda: datetime.now(UTC),
        mailbox=ImapMailbox,
        transport=SmtpTransport,
        save_copy=SecretWriter(environment).save,
    )


def _parser(t: Translator) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="simple-dms", description=t(N_("Email dead man's switch"))
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"simple-dms {version('simple-dms')}",
        help=t(N_("show the version")),
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    commands.add_parser("init", help=t(N_("create a commented configuration file")))
    seal = commands.add_parser("seal", help=t(N_("encrypt the final message")))
    seal.add_argument("file", type=Path, metavar="FILE", help=t(N_("final message, in UTF-8")))
    seal.add_argument("--output", type=Path, metavar="PDF", help=t(N_("default: final.pdf")))
    rehearse = commands.add_parser(
        "rehearse", help=t(N_("check that recipients can open the message"))
    )
    rehearse.add_argument("--recipient", metavar="ADDRESS", help=t(N_("default: every recipient")))
    dry_run = commands.add_parser("dry-run", help=t(N_("show the emails that would be sent")))
    dry_run.add_argument("--send", action="store_true", help=t(N_("also send them to yourself")))
    commands.add_parser("arm", help=t(N_("start the countdown")))
    commands.add_parser("disarm", help=t(N_("cancel all pending sends")))
    status = commands.add_parser("status", help=t(N_("show the state of the switch")))
    status.add_argument("--json", action="store_true", help=t(N_("machine-readable output")))
    commands.add_parser("run", help=t(N_("repeat checks until stopped")))
    commands.add_parser("check", help=t(N_("run one check")))
    return parser


def main(
    arguments: Sequence[str] | None = None,
    *,
    services: Services | None = None,
    environment: Mapping[str, str] = os.environ,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    ask: Callable[[str], str] = input,
    ask_secret: Callable[[str], str] = getpass.getpass,
    is_terminal: Callable[[], bool] = lambda: sys.stdin.isatty(),
) -> int:
    options = _parser(translator(system_language(environment))).parse_args(arguments)
    command = Command(
        options,
        services or default_services(environment),
        environment,
        stdout or sys.stdout,
        stderr or sys.stderr,
        ask,
        ask_secret,
        is_terminal,
    )
    try:
        return getattr(command, options.command.replace("-", "_"))()
    except Stop as stop:
        code, lines = stop.code, stop.lines
    except LockTimeout:
        code, lines = LOCKED, (command.t(N_("Another command is still running. Try again.")),)
    except StateError as error:
        code, lines = BAD_STATE, (command.t(N_("The state cannot be used: {error}"), error=error),)
    except OSError as error:
        text = clean(f"{error.filename or ''} {error.strerror or error}")
        code, lines = FAILED, (command.t(N_("Storage failure: {error}"), error=text),)
    except (KeyboardInterrupt, EOFError):
        code, lines = FAILED, ("", command.t(N_("Interrupted.")))
    for line in lines:
        print(line, file=command.stderr)
    return code


@dataclass
class Command:
    options: argparse.Namespace
    services: Services
    environment: Mapping[str, str]
    stdout: TextIO
    stderr: TextIO
    ask: Callable[[str], str]
    ask_secret: Callable[[str], str]
    is_terminal: Callable[[], bool]

    def __post_init__(self) -> None:
        self.store = StateStore(self.services.state_dir)
        # Commands started by a person show texts, and only write events to the file.
        path = self.services.state_dir / "events.jsonl"
        self.events = EventLog(self.services.clock, path, io.StringIO(), io.StringIO())
        self.active = ActiveConfiguration(self.services, self.store, self.events)
        self.t = translator(system_language(self.environment))

    def say(self, text: str = "") -> None:
        print(text, file=self.stdout)

    def warn(self, text: str) -> None:
        print(text, file=self.stderr)

    def use_language(self, config: Config) -> None:
        self.t = translator(config.person.language)

    def confirm(self, question: str) -> bool:
        with suppress(EOFError):
            answer = self.ask(f"{question} {self.t(N_('Type "y" to continue:'))} ")
            return answer.strip().lower() == "y"
        return False

    def config_problems(self, error: ConfigError) -> list[str]:
        return [f"{problem.setting}: {self.t.message(problem)}" for problem in error.problems]

    def load(self, recipients_required: bool) -> Loaded:
        """The files supplied by the user."""
        try:
            loaded = validate(Files.read(self.services.config_dir), recipients_required)
        except ConfigError as error:
            raise Stop(
                BAD_CONFIGURATION,
                self.t(N_("The configuration is not valid:")),
                *self.config_problems(error),
            ) from error
        self.use_language(loaded.config)
        return loaded

    # On the user's computer

    def init(self) -> int:
        """Create what is missing in the overlay directory, and never change what exists."""
        package = resources.files("simple_dms")
        manifests = package.joinpath("deploy")
        overlay = manifests.joinpath("kustomization.yaml").read_text("utf-8")
        overlay = overlay.replace("VERSION", version("simple-dms"))
        directory = self.services.config_dir
        created = N_("{path} was created.")
        results = [
            (directory / "base", create_directory, manifests.joinpath("base"), created),
            (directory / "kustomization.yaml", create_private, overlay.encode(), created),
            (
                directory / "config.toml",
                create_private,
                package.joinpath("example.toml").read_bytes(),
                N_("{path} was created. Complete it, then run: seal"),
            ),
        ]
        existing = []
        for path, create, content, text in results:
            try:
                create(path, content)
            except FileExistsError:
                existing.append(self.t(N_("{path} already exists and was not changed."), path=path))
            else:
                self.say(self.t(text, path=path))
        if len(existing) == len(results):
            raise Stop(FAILED, *existing)
        for line in existing:
            self.say(line)
        return OK

    def refuse_in_the_cluster(self) -> None:
        """SECRET_2 must never be typed in the cluster, or displayed while it is typed."""
        if "KUBERNETES_SERVICE_HOST" in self.environment:
            raise Stop(
                BAD_CONFIGURATION,
                self.t(
                    N_(
                        "This command needs the passphrase, which must never enter the cluster. "
                        "Run it on your computer."
                    )
                ),
            )
        if not self.is_terminal():
            raise Stop(
                BAD_CONFIGURATION,
                self.t(N_("This command needs a terminal to ask for the passphrase.")),
            )

    def seal(self) -> int:
        self.refuse_in_the_cluster()
        config = self.load_settings()
        text = self.read_message()
        fonts = self.fonts(config)
        if refused := sealed.refused_characters(text, fonts):
            raise Stop(
                FAILED,
                self.t(N_("Recipients would not see these characters correctly:")),
                *(_describe(character) for character in refused),
                self.t(N_("Remove them, or add a font with the setting final.extra_fonts.")),
            )
        passphrase = self.ask_secret(self.t(N_("Passphrase of the final message: ")))
        if self.ask_secret(self.t(N_("Type it again: "))) != passphrase:
            raise Stop(FAILED, self.t(N_("The two values are different. Nothing was written.")))
        self.check_passphrase(passphrase, config, FAILED)
        pdf = sealed.create_pdf(text, passphrase, fonts)
        if len(pdf) > sealed.MAX_PDF_SIZE:
            raise Stop(
                FAILED,
                self.t(
                    N_("The encrypted message is too large: {size} KiB instead of {limit} KiB."),
                    size=-(-len(pdf) // 1024),
                    limit=sealed.MAX_PDF_SIZE // 1024,
                ),
            )
        output = self.options.output or self.services.config_dir / "final.pdf"
        check = output.with_name("final.check")
        write_private(output, pdf)
        write_private(check, sealed.create_check(pdf, passphrase))
        self.say(self.t(N_("Encrypted message: {path}"), path=output))
        self.say(self.t(N_("Verification file: {path}"), path=check))
        self.say(
            self.t(
                N_(
                    "The original file was not deleted: {path}\n"
                    "Never deploy it, and keep the passphrase in your vault."
                ),
                path=self.options.file,
            )
        )
        return OK

    def fonts(self, config: Config) -> list[Path]:
        fonts = [self.services.config_dir / name for name in config.extra_fonts]
        try:
            sealed.refused_characters("", fonts)
        except sealed.SealedError as error:
            raise Stop(FAILED, self.t.known(str(error))) from error
        return fonts

    def check_passphrase(self, passphrase: str, config: Config, code: int) -> None:
        if problems := passphrase_problems(passphrase, config, sent_texts()):
            raise Stop(
                code,
                self.t(N_("This passphrase cannot be used:")),
                *(f"- {self.t.message(problem)}" for problem in problems),
            )

    def rehearse(self) -> int:
        self.refuse_in_the_cluster()
        loaded = self.load(recipients_required=False)
        config = loaded.config
        recipients = self.chosen_recipients(config)
        fonts = self.fonts(config)
        events = self.displayed_events()
        events.add_secrets(config.secrets)
        passphrase = self.ask_secret(self.t(N_("Passphrase of the final message: ")))
        events.add_secrets([passphrase] if passphrase else [])
        try:
            self.check_match(loaded, passphrase)
            self.check_passphrase(passphrase, config, BAD_CONFIGURATION)
        except Stop:
            events.record("rehearsal_refused", error="this passphrase cannot be used")
            raise
        question = self.t(N_("A test email will be sent to these recipients:"))
        addresses = "\n".join(f"- {recipient.address}" for recipient in recipients)
        if not self.confirm(f"{question}\n{addresses}\n"):
            raise Stop(FAILED, self.t(N_("Nothing was sent.")))
        code = rehearsal.new_code()
        # Displayed first, so that an interruption cannot lose a code already sent.
        self.say(self.t(N_("Code that each recipient must give you: {code}"), code=code))
        transport = self.services.transport(config.account)
        result = OK
        for address, error in rehearsal.send(
            config, recipients, passphrase, code, transport, events, fonts
        ):
            if error is None:
                self.say(self.t(N_("{address}: sent"), address=address))
            else:
                text = N_("{address}: not sent ({error})")
                self.say(self.t(text, address=address, error=self.t.known(error)))
                result = FAILED
        return result

    def chosen_recipients(self, config: Config) -> tuple[Recipient, ...]:
        if not config.recipients:
            raise Stop(BAD_CONFIGURATION, self.t(N_("No recipient is configured.")))
        wanted = self.options.recipient
        if wanted is None:
            return config.recipients
        chosen = tuple(r for r in config.recipients if r.address.lower() == wanted.lower())
        if not chosen:
            text = N_("{address} is not one of the configured recipients.")
            raise Stop(BAD_CONFIGURATION, self.t(text, address=clean(wanted)))
        return chosen

    def check_match(self, loaded: Loaded, passphrase: str) -> None:
        if passphrase.isascii() and sealed.matches_passphrase(loaded.pdf, loaded.check, passphrase):
            return
        text = N_(
            "This is not the passphrase used to create final.pdf. Correct it, or run again: seal"
        )
        raise Stop(BAD_CONFIGURATION, self.t(text))

    def load_settings(self) -> Config:
        """config.toml alone, because the encrypted message does not exist yet."""
        content = Files.read(self.services.config_dir).contents[0]
        if content is None:
            text = N_("config.toml is missing or cannot be read. Run first: init")
            raise Stop(BAD_CONFIGURATION, self.t(text))
        try:
            config = parse(content, sent_texts())
        except ConfigError as error:
            raise Stop(
                BAD_CONFIGURATION,
                self.t(N_("The configuration is not valid:")),
                *self.config_problems(error),
            ) from error
        self.use_language(config)
        return config

    def read_message(self) -> str:
        path = self.options.file
        try:
            text = path.read_text("utf-8")
        except UnicodeDecodeError as error:
            raise Stop(FAILED, self.t(N_("{path} is not a UTF-8 text."), path=path)) from error
        if not text.strip():
            raise Stop(FAILED, self.t(N_("{path} is empty."), path=path))
        return text

    # In the pod

    def check(self) -> int:
        return Checker(self.services, self.public_events()).run()

    def run(self) -> int:
        stop = threading.Event()
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, lambda *_: stop.set())
        repeat(Checker(self.services, self.public_events(), stop.is_set), stop)
        return OK

    def public_events(self) -> EventLog:
        """The cluster collects the standard output and errors of checks."""
        return EventLog(self.services.clock, self.events.path, self.stdout, self.stderr)

    def arm(self) -> int:
        services = self.services
        loaded = self.load(recipients_required=True)
        config = loaded.config
        self.events.add_secrets(config.secrets)
        stored = [services.state_dir / name for name in ("state.json", "active.json", "lock")]
        exposed = exposed_files([services.config_dir / n for n in loaded.files.as_dict()] + stored)
        if exposed:
            raise Stop(
                BAD_CONFIGURATION,
                self.t(N_("Other users can access these files. Correct their permissions:")),
                *map(str, exposed),
            )
        with lock(services.state_dir):
            previous = self.confirm_arming(config)
            try:
                mailbox = services.mailbox(config)
                positions = mailbox.latest()
                services.transport(config.account).test()
            except MailboxError as error:
                text = N_("The mailbox cannot be read: {error}")
                raise Stop(FAILED, self.t(text, error=error)) from error
            except SendError as error:
                text = N_("Emails cannot be sent: {error}")
                hidden = clean(str(error), config.secrets)
                raise Stop(FAILED, self.t(text, error=hidden)) from error
            self.active.activate(loaded)
            copy_error = self.active.save_copy(loaded)
            now = services.clock()
            state = State(
                status="armed",
                status_reason=N_("the arm command was run"),
                armed_at=now,
                config_digest=loaded.digest,
                last_proof_at=previous.last_proof_at if previous else None,
                mailbox_positions=positions,
                last_check_at=now,
                last_mailbox_success_at=now,
            )
            state = engine.restart(state, config.timing, now)
            self.store.save(state)
            self.events.record("armed", deadline=state.deadline)
        self.say(self.t(messages.STATUS_TEXTS["armed"]))
        for line in messages.date_lines(self.t, config, state, now, detailed=True):
            self.say(line)
        earliest = engine.earliest_final(state, config.timing, now)
        if earliest != state.deadline:
            self.warn(
                self.t(
                    N_(
                        "Warning: the first alert is so late that the minimum notice delays the "
                        "final email beyond the deadline."
                    )
                )
            )
        if copy_error is not None:
            self.warn(self.t.known(copy_error))
        if _only_inbox(state):
            self.warn(self.t(NO_JUNK_FOLDER))
            if mailbox.other_folders:
                self.warn(self.t(N_("Other folders of this mailbox:")))
            for name in mailbox.other_folders:
                self.warn(f"- {name}")
        return OK

    def confirm_arming(self, config: Config) -> State | None:
        """Ask before replacing a state, or creating one that may have been lost."""
        try:
            state = self.store.load()
        except StateError as error:
            question = (
                N_(
                    "No state is stored. This is normal the first time. Otherwise, the state was "
                    "lost."
                )
                if isinstance(error, StateMissing)
                else N_("The stored state is damaged and will be replaced.")
            )
            self.confirm_or_stop(self.t(question))
            return None
        now = self.services.clock()
        if engine.clock_is_behind(state, now):
            zone = config.person.timezone
            question = self.t(
                N_("The clock shows {now}, but the last check was made at {last}."),
                now=format_time(now, zone),
                last=format_time(state.last_check_at or now, zone),
            )
            self.confirm_or_stop(question, BAD_STATE)
        if state.status in ("armed", "delivering"):
            status = self.t(messages.STATUS_TEXTS[state.status])
            self.confirm_or_stop(
                f"{status} {self.t(N_('Arming it again restarts the countdown.'))}"
            )
        return state

    def confirm_or_stop(self, question: str, code: int = FAILED) -> None:
        if not self.confirm(question):
            raise Stop(code, self.t(N_("Nothing was changed.")))

    def disarm(self) -> int:
        with lock(self.services.state_dir):
            loaded = self.active.current()
            if loaded is not None:
                self.use_language(loaded.config)
            state = self.store.load()
            if state.status == "failed":
                if state.status_before_failure != "disarmed":
                    self.store.save(replace(state, status_before_failure="disarmed"))
                    self.events.record("disarmed")
                self.say(self.t(messages.STATUS_TEXTS["failed"]))
                self.say(self.t(N_("It will be disarmed once a valid configuration is deployed.")))
                return OK
            self.active.forget_rejection()
            if state.status in ("armed", "delivering"):
                state = replace(
                    state,
                    status="disarmed",
                    status_reason=N_("the disarm command was run"),
                    pending_confirmation_at=None,
                )
                self.store.save(state)
                self.events.record("disarmed")
        self.say(self.t(messages.STATUS_TEXTS[state.status]))
        return OK

    # Dry run

    def dry_run(self) -> int:
        """Never contacts recipients and never writes the state."""
        loaded = self.active.current() or self.load(recipients_required=False)
        config = loaded.config
        self.use_language(config)
        state, no_dates = self.countdown()
        if no_dates is not None:
            self.warn(no_dates)
        planned = self.planned_emails(loaded, state, no_dates or "")
        for heading, email in planned:
            self.show_email(heading, email)
        if not config.recipients:
            self.say(self.t(messages.NO_RECIPIENT))
        if not self.options.send:
            return OK
        return self.send_copies(config, planned)

    def countdown(self) -> tuple[State | None, str | None]:
        """The state if a countdown is running; otherwise, a text to show instead of the dates."""
        in_the_pod = "KUBERNETES_SERVICE_HOST" in self.environment
        try:
            state = self.store.load()
        except StateMissing:
            return None, self.t(messages.NO_DATES[None if in_the_pod else "computer"])
        except StateError:
            return None, self.t(messages.NO_DATES["damaged"])
        if state.status != "armed":
            return None, self.t(messages.NO_DATES[state.status])
        return state, None

    def planned_emails(
        self, loaded: Loaded, state: State | None, no_dates: str
    ) -> list[tuple[str, Email]]:
        """Each email with a heading, in the order in which they would be sent."""
        config, t = loaded.config, self.t
        deadline = state.deadline if state else None
        earliest = (
            engine.earliest_final(state, config.timing, self.services.clock()) if state else None
        )

        def shown(time: datetime | None) -> str:
            return format_time(time, config.person.timezone) if time else no_dates

        emails = []
        offsets = sorted(config.timing.alerts, reverse=True)
        for number, offset in enumerate(offsets, 1):
            planned = shown(deadline - offset if deadline else None)
            heading = t(messages.DRY_RUN_ALERT, number=number, count=len(offsets), time=planned)
            emails.append((heading, messages.alert_with(config, offset, shown(deadline))))
        for recipient in config.recipients:
            heading = t(messages.DRY_RUN_FINAL, address=recipient.address, time=shown(earliest))
            emails.append((heading, messages.final(config, recipient, loaded.pdf)))
        return emails

    def show_email(self, heading: str, email: Email) -> None:
        self.say(f"=== {heading}")
        self.say(self.t(N_("To: {address}"), address=email.to))
        self.say(self.t(N_("Title: {title}"), title=email.subject))
        if email.attachment is not None:
            self.say(self.t(N_("Attachment: {name}"), name=email.attachment.name))
        self.say()
        self.say(email.body)

    def send_copies(self, config: Config, planned: list[tuple[str, Email]]) -> int:
        events = self.events
        if "KUBERNETES_SERVICE_HOST" not in self.environment:
            events = self.displayed_events()
        events.add_secrets(config.secrets)
        sender = Sender(config, self.services.transport(config.account), events)
        count, result = 0, OK
        for heading, email in planned:
            try:
                sender.send(messages.dry_run(config, email, heading))
                count += 1
            except SendError as error:
                self.warn(self.t(N_("Emails cannot be sent: {error}"), error=error))
                result = FAILED
                if not error.logged_in:
                    break  # the others would fail too
        text = N_("Test emails sent to {address}: {count}")
        self.say(self.t(text, count=count, address=config.person.address))
        return result

    def displayed_events(self) -> EventLog:
        """The user's computer has no state directory: events are only displayed."""
        return EventLog(self.services.clock, None, self.stderr, self.stderr)

    # Status

    def status(self) -> int:
        loaded = self.active.current()
        rejected = self.active.record().rejected_digest is not None
        problems: list[str] | None = None  # of the files supplied by the user
        try:
            user = validate(Files.read(self.services.config_dir), recipients_required=False)
            problems = []
        except ConfigError as error:
            user = None
            if loaded is not None:
                self.use_language(loaded.config)
            problems = self.config_problems(error)
        if loaded is not None:
            self.use_language(loaded.config)
        elif user is not None:
            self.use_language(user.config)

        state: State | None = None
        failure: StateError | None = None
        try:
            state = self.store.load()
        except StateError as error:
            failure = error
            # Before the first arming, show the settings that would be used.
            loaded = loaded or user
        config = loaded.config if loaded else None
        now = self.services.clock()

        if self.options.json:
            self.say(json.dumps(_status_data(config, state, now, rejected), indent=1))
            if failure is not None and not isinstance(failure, StateMissing):
                self.warn(str(failure))
            return BAD_STATE if failure else OK

        if isinstance(failure, StateMissing):
            self.say(
                self.t(
                    N_(
                        "No state is stored: the switch has never been armed, or its state was "
                        "lost. To create it, run: simple-dms arm"
                    )
                )
            )
        elif failure is not None:
            self.warn(self.t(N_("The state cannot be used: {error}"), error=failure))
        if state is not None:
            for line in self.state_lines(config, state, now):
                self.say(line)
        if rejected:
            self.say(self.t(messages.CONFIG_REJECTED))
        if problems:
            self.say(self.t(N_("The configuration is not valid:")))
        elif failure is not None:
            self.say(self.t(N_("The configuration is valid.")))
        for problem in problems:
            self.say(f"- {problem}")
        for line in self.settings_lines(config):
            self.say(line)
        return BAD_STATE if failure else OK

    def state_lines(self, config: Config | None, state: State, now: datetime) -> list[str]:
        t = self.t
        zone = config.person.timezone if config else "UTC"
        first, *others = messages.status_lines(t, config, state, now, detailed=True)
        lines = [first]
        if state.status_reason is not None:
            lines.append(t(N_("Reason: {reason}"), reason=t.known(state.status_reason)))
        if state.status == "failed":
            lines.append(
                t(
                    N_(
                        "To restart it, deploy a valid configuration, or correct the problem and "
                        "run: simple-dms arm"
                    )
                )
            )
        lines += others
        if state.login_refusals and state.retry_login_at is not None:
            waiting = now < state.retry_login_at
            attempt = format_time(state.retry_login_at, zone) if waiting else t(AS_NEEDED)
            lines.append(
                t(
                    N_("Refused logins: {count}. Next attempt: {time}"),
                    count=state.login_refusals,
                    time=attempt,
                )
            )
        lines += _delivery_lines(t, state, zone)
        lines += messages.error_lines(t, state, zone)
        if _only_inbox(state):
            lines.append(t(NO_JUNK_FOLDER))
        return lines

    def settings_lines(self, config: Config | None) -> list[str]:
        if config is None:
            return [self.t(N_("The settings are not available."))]
        lines = [f"- {line}" for line in messages.timing_values(config.timing)]
        lines.insert(0, self.t(messages.TIMING_VALUES))
        if config.recipients:
            lines.append(self.t(N_("Recipients:")))
            lines += [f"- {recipient.address}" for recipient in config.recipients]
        else:
            lines.append(self.t(messages.NO_RECIPIENT))
        return lines


def _only_inbox(state: State) -> bool:
    return set(state.mailbox_positions) == {"INBOX"}


def _describe(character: str) -> str:
    code = f"U+{ord(character):04X}"
    return f"{character} ({code})" if character.isprintable() else code


def _delivery_lines(t: Translator, state: State, zone: str) -> list[str]:
    lines = []
    for delivery in state.deliveries:
        if delivery.sent_at is not None:
            text = t(N_("sent at {time}"), time=format_time(delivery.sent_at, zone))
        elif delivery.status == "sending":
            text = t(N_("interrupted, may have been sent"))
        else:
            text = t(N_("not sent yet"))
        if delivery.last_error is not None:
            text += f" ({delivery.last_error})"
        lines.append(t(N_("Final email to {address}: {text}"), address=delivery.address, text=text))
    return lines


def _status_data(
    config: Config | None, state: State | None, now: datetime, rejected: bool
) -> dict[str, object]:
    """Stable keys of contracts/cli.md."""

    def time(value: datetime | None) -> str | None:
        return value.isoformat() if value else None

    def seconds(value: timedelta | tuple[timedelta, ...]) -> int | list[int]:
        if isinstance(value, tuple):
            return [int(item.total_seconds()) for item in value]
        return int(value.total_seconds())

    shown = state or State()
    deadline = shown.deadline if shown.status in ("armed", "delivering") else None
    timing = config.timing if config else None
    return {
        "status": state.status if state else None,
        "status_reason": shown.status_reason,
        "armed_at": time(shown.armed_at),
        "last_proof_at": time(shown.last_proof_at),
        "deadline": time(deadline),
        "remaining_seconds": (
            max(0, int((deadline - now).total_seconds())) if deadline is not None else None
        ),
        "next_alert_at": time(engine.next_alert(shown, timing)) if timing else None,
        "earliest_final_at": (time(engine.earliest_final(shown, timing, now)) if timing else None),
        "last_check_at": time(shown.last_check_at),
        "last_mailbox_success_at": time(shown.last_mailbox_success_at),
        "timing": {n: seconds(v) for n, v in vars(timing).items()} if timing else None,
        "config_rejected": rejected,
        "recipient_count": len(config.recipients) if config else None,
        "deliveries": [
            {
                "address": delivery.address,
                "status": delivery.status,
                "attempts": delivery.attempts,
                "sent_at": time(delivery.sent_at),
                "last_error": delivery.last_error,
            }
            for delivery in shown.deliveries
        ],
        "last_errors": {
            category: {"error": failure.error, "since": time(failure.since)}
            for category, failure in shown.last_errors.items()
        },
        "login_refusals": shown.login_refusals,
        "retry_login_at": time(shown.retry_login_at),
    }
