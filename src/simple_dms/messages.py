"""Content of every email. Rules: contracts/emails.md."""

import re
from dataclasses import replace
from datetime import datetime, timedelta

from simple_dms import engine
from simple_dms.config import Config, Recipient, Timing, format_duration
from simple_dms.events import clean
from simple_dms.i18n import N_, Translator, format_time, sent, translator
from simple_dms.sender import Attachment, Email
from simple_dms.state import State

PREFIX = "[simple-dms]"

ALERT_SUBJECT = sent("{remaining} left")
ALERT_BODY = sent(
    """Hello {name},

simple-dms has not received any proof of life from you recently. If you do nothing, your final \
message will be sent.

Time remaining: {remaining}
Deadline: {deadline}

To confirm that you are alive, reply to this email and write your proof-of-life secret in your \
reply. You can also send a new email to {service} with this title: {title}

You will receive a confirmation. Without a confirmation, your proof of life was not accepted.
"""
)

FINAL_SUBJECT = sent("A message from {name}")
FINAL_BODY = sent(
    """Hello,

{name} prepared the attached message for you. It was to be sent if {name} stopped responding, and \
{name} has not responded for some time.

This email was sent automatically by simple-dms.
"""
)
INSTRUCTIONS = sent(
    """The message is protected by a passphrase, which {name} shared with you in advance. To read \
it:

1. Save the attachment on a computer or phone.
2. Open it with a web browser or any PDF reader.
3. Enter the passphrase exactly as it was given to you, including capital letters and spaces.
4. If it does not open, try another free PDF reader.
"""
)
NOTE_HEADING = sent("Note from {name}:")

TEST_MARKER = sent("[TEST]")
REHEARSAL_SUBJECT = sent("Can you open this message?")
REHEARSAL_BODY = sent(
    """Hello,

This is a test. {name} is fine and nothing has happened. {name} may one day send you an encrypted \
message with simple-dms, and wants to check that you can open it. The attached file is only an \
example.
"""
)
REHEARSAL_CODE = sent(
    """The file contains a 6-digit code. Reply to this email with the code: your reply goes to \
{name}.

If you no longer have the passphrase or cannot open the file, tell {name}.
"""
)

DRY_RUN_NOTICE = sent(
    "You asked for this copy with the dry-run command. The countdown has not changed."
)
DRY_RUN_ALERT = sent("Alert {number} of {count}, planned: {time}")
DRY_RUN_FINAL = sent("Final email to {address}, at the earliest: {time}")
NO_DATES = {
    None: sent("No dates: the switch has never been armed, or its state was lost."),
    "computer": sent("No dates: they are known only in the pod."),
    "damaged": sent("No dates: the stored state cannot be used."),
    "disarmed": sent("No dates: the switch is disarmed."),
    "delivering": sent("No dates: the final message is being sent."),
    "delivered": sent("No dates: the final message was sent to every recipient."),
    "failed": sent("No dates: the switch has failed."),
}

CONFIRMATION_SUBJECT = sent("Proof of life accepted")
CONFIRMATION_BODY = sent(
    """Hello {name},

Your proof of life was accepted.

Received: {received}
New deadline: {deadline}
"""
)
FIRST_ALERT = sent("First alert: {time}")
NOT_YOU = sent(
    """If you did not send it, someone else knows your proof-of-life secret. Change the setting \
{setting} and deploy the configuration again.
"""
)

INTERRUPTION_SUBJECT = sent("Final delivery interrupted")
INTERRUPTION_BODY = sent(
    """Hello {name},

Your proof of life arrived while your final message was being sent. The remaining emails were \
cancelled and the switch is now disarmed. Arm it again when you are ready.
"""
)
CONTACTED = sent("These recipients have already received the final message:")
MAYBE_CONTACTED = sent("These recipients may have received it, because a send was interrupted:")
NOBODY_CONTACTED = sent("No recipient was contacted.")

WARNING_SUBJECT = sent("The mailbox cannot be read")
WARNING_BODY = sent(
    """Hello {name},

simple-dms cannot read the mailbox of the service account. Your final message is on hold, because \
a proof of life could be waiting there.

Time of the failure: {time}
Error: {error}

simple-dms will keep trying. If you send a proof of life now, it will be taken into account once \
the mailbox can be read again.
"""
)
WARNING_LOGIN = sent(
    """The mail server refused the login. Check the password of the service account. If it has \
changed, deploy the new one.

Next attempt: {time}
"""
)

APPLIED_SUBJECT = sent("New configuration in use")
APPLIED_BODY = sent(
    """Hello {name},

Your new configuration is valid and now in use.
"""
)
CHANGED = sent("Changed settings:")
CHANGES_UNKNOWN = sent("The list of changed settings is not available.")
RESTARTED = sent("The countdown has restarted. New deadline: {deadline}")
TIMING_VALUES = sent("Durations now in effect:")
NO_RECIPIENT = sent("No recipient is configured. At least one is needed to arm the switch.")

ERROR_SUBJECT = sent("Configuration error")
ERROR_BODY = sent(
    """Hello {name},

Your new configuration is not valid, so it is not used. The previous configuration stays in use.
"""
)
SETTINGS_IN_ERROR = sent("Settings in error:")
RECIPIENTS_REMOVED = sent(
    """All recipients were removed. The previous recipients will still receive the final message, \
unless you disarm the switch.
"""
)
FAILED_SUBJECT = sent("The switch has failed")
FAILED_BODY = sent(
    """Hello {name},

The mail server refused the login of your new configuration. The switch has failed and does \
nothing more: you will receive no alert, and your final message will not be sent.

Check the username and password of the service account, then deploy the corrected configuration. \
If they were already correct, run this command once the mail server accepts them again: \
simple-dms arm

This is the only email about this problem.
"""
)

STATUS_TEXTS = {
    None: sent("The switch has never been armed."),
    "disarmed": sent("The switch is disarmed."),
    "armed": sent("The switch is armed."),
    "delivering": sent("The final message is being sent."),
    "delivered": sent("The final message was sent to every recipient."),
    "failed": sent("The switch has failed and does nothing more."),
}

TIME_REMAINING = sent("Time remaining: {remaining}")
DEADLINE = sent("Deadline: {time}")
NEXT_ALERT = sent("Next alert: {time}")
EARLIEST_FINAL = N_("Earliest final email: {time}")
LAST_PROOF = sent("Last proof of life: {time}")
LAST_CHECK = N_("Last check: {time}")
LAST_READING = sent("Last successful mailbox reading: {time}")
NONE = sent("none")
ERROR = sent("Error ({category}) since {time}: {error}")
CONFIG_REJECTED = sent("The latest configuration was rejected.")

STATUS_SUBJECT = sent("Status of the switch")
STATUS_BODY = sent(
    """Hello {name},

You asked for the status of simple-dms.
"""
)
REQUEST_ONLY = sent("Your request did not change the countdown.")
REQUEST_RESTARTED = sent(
    """The deadline had passed, so your request counted as a proof of life: the countdown has \
restarted.
"""
)
REQUEST_INTERRUPTED = sent(
    """Your final message was being sent, so your request counted as a proof of life: the \
remaining emails were cancelled and the switch is now disarmed.
"""
)


def _to_person(config: Config, email_type: str, title: str, body: str) -> Email:
    return Email(email_type, "monitored_person", config.person.address, f"{PREFIX} {title}", body)


def _time(config: Config, time: datetime | None) -> str:
    assert time is not None  # noqa: S101 - guaranteed by the caller
    return format_time(time, config.person.timezone)


def alert(config: Config, state: State, now: datetime) -> Email:
    assert state.deadline is not None  # noqa: S101 - guaranteed by the validation of the state
    return alert_with(config, state.deadline - now, _time(config, state.deadline))


def alert_with(config: Config, time_left: timedelta, deadline: str) -> Email:
    """`deadline` is already a text: a dry run may have no date to show."""
    t = translator(config.person.language)
    remaining = t.duration(time_left)
    title = t(ALERT_SUBJECT, remaining=remaining)
    # Every word of the proof-of-life title, so that a reply is a proof of life.
    expected = re.findall(r"\w+(?:-\w+)*", config.proof_subject)
    if reminder := " ".join(word for word in expected if word.casefold() != "simple-dms"):
        title = f"{reminder}? {title}"
    body = t(
        ALERT_BODY,
        name=config.person.name,
        remaining=remaining,
        deadline=deadline,
        service=config.account.address,
        title=config.proof_subject,
    )
    return _to_person(config, "alert", title, body)


def _instructions(t: Translator, config: Config, recipient: Recipient) -> str:
    text = t(INSTRUCTIONS, name=config.person.name)
    if recipient.note is not None:
        text += f"\n{t(NOTE_HEADING, name=config.person.name)}\n{recipient.note}\n"
    return text


def final(config: Config, recipient: Recipient, pdf: bytes) -> Email:
    t = translator(recipient.language)
    name = config.person.name
    subject = config.final_subject
    return Email(
        "final",
        "recipient",
        recipient.address,
        t(FINAL_SUBJECT, name=name) if subject is None else subject,
        t(FINAL_BODY, name=name) + "\n" + _instructions(t, config, recipient),
        attachment=Attachment("message.pdf", pdf),
    )


def rehearsal(config: Config, recipient: Recipient, pdf: bytes) -> Email:
    t = translator(recipient.language)
    name = config.person.name
    body = [
        t(REHEARSAL_BODY, name=name),
        _instructions(t, config, recipient),
        t(REHEARSAL_CODE, name=name),
    ]
    return Email(
        "rehearsal",
        "recipient",
        recipient.address,
        f"{PREFIX} {t(TEST_MARKER)} {t(REHEARSAL_SUBJECT)}",
        "\n".join(body),
        reply_to=config.person.address,
        attachment=Attachment("test.pdf", pdf),
    )


def dry_run(config: Config, email: Email, heading: str) -> Email:
    """A copy for the monitored person, whoever the email is for."""
    t = translator(config.person.language)
    marker = t(TEST_MARKER)
    title = email.subject.removeprefix(f"{PREFIX} ")
    body = f"{marker} {t(DRY_RUN_NOTICE)}\n{heading}\n\n{email.body}"
    copy = _to_person(config, "dry_run", f"{marker} {title}", body)
    return replace(copy, attachment=email.attachment)


def confirmation(config: Config, state: State, received_at: datetime) -> Email:
    t = translator(config.person.language)
    body = t(
        CONFIRMATION_BODY,
        name=config.person.name,
        received=_time(config, received_at),
        deadline=_time(config, state.deadline),
    )
    if first := engine.next_alert(state, config.timing):
        body += t(FIRST_ALERT, time=_time(config, first)) + "\n"
    body += "\n" + t(NOT_YOU, setting="monitored_person.secret")
    return _to_person(config, "confirmation", t(CONFIRMATION_SUBJECT), body)


def _list(heading: str, items: tuple[str, ...]) -> str:
    return "\n" + "\n".join([heading, *(f"- {item}" for item in items)]) + "\n"


def interruption(config: Config, state: State) -> Email:
    t = translator(config.person.language)
    contacted = tuple(d.address for d in state.deliveries if d.status == "sent")
    maybe = tuple(d.address for d in state.deliveries if d.status == "sending")
    body = t(INTERRUPTION_BODY, name=config.person.name)
    if contacted:
        body += _list(t(CONTACTED), contacted)
    if maybe:
        body += _list(t(MAYBE_CONTACTED), maybe)
    if not contacted and not maybe:
        body += "\n" + t(NOBODY_CONTACTED) + "\n"
    return _to_person(config, "interruption", t(INTERRUPTION_SUBJECT), body)


def warning(
    config: Config, error: str, failed_at: datetime, retry_login_at: datetime | None
) -> Email:
    """`retry_login_at` is None unless the login was refused."""
    t = translator(config.person.language)
    body = t(
        WARNING_BODY,
        name=config.person.name,
        time=_time(config, failed_at),
        error=clean(t.known(error), config.secrets),
    )
    if retry_login_at is not None:
        body += "\n" + t(WARNING_LOGIN, time=_time(config, retry_login_at))
    return _to_person(config, "warning", t(WARNING_SUBJECT), body)


def date_lines(
    t: Translator, config: Config | None, state: State, now: datetime, *, detailed: bool
) -> list[str]:
    """Only while a countdown is running or a delivery is in progress."""
    if state.status not in ("armed", "delivering") or state.deadline is None:
        return []
    times = [(DEADLINE, state.deadline)]
    if config is not None:
        times.append((NEXT_ALERT, engine.next_alert(state, config.timing)))
        if detailed:
            times.append((EARLIEST_FINAL, engine.earliest_final(state, config.timing, now)))
    zone = config.person.timezone if config else "UTC"
    return [t(text, time=format_time(time, zone)) for text, time in times if time is not None]


def status_lines(
    t: Translator, config: Config | None, state: State, now: datetime, *, detailed: bool
) -> list[str]:
    """Shared by the status command, which is `detailed`, and the status reply."""
    lines = [t(STATUS_TEXTS[state.status])]
    if state.status == "armed" and state.deadline is not None:
        lines.append(t(TIME_REMAINING, remaining=t.duration(state.deadline - now)))
    lines += date_lines(t, config, state, now, detailed=detailed)
    zone = config.person.timezone if config else "UTC"
    times = [(LAST_PROOF, state.last_proof_at), (LAST_READING, state.last_mailbox_success_at)]
    if detailed:
        times.insert(1, (LAST_CHECK, state.last_check_at))
    for text, time in times:
        lines.append(t(text, time=format_time(time, zone) if time else t(NONE)))
    return lines


def error_lines(t: Translator, state: State, zone: str) -> list[str]:
    return [
        t(
            ERROR,
            category=category,
            time=format_time(failure.since, zone),
            error=t.known(failure.error),
        )
        for category, failure in sorted(state.last_errors.items())
    ]


def status_reply(
    config: Config, state: State, now: datetime, requested_at: datetime, rejected: bool
) -> Email:
    t = translator(config.person.language)
    lines = status_lines(t, config, state, now, detailed=False)
    # A mail server can name a recipient, or repeat a secret, in its errors.
    recipients = [recipient.address for recipient in config.recipients]
    recipients += [delivery.address for delivery in state.deliveries]
    hidden = (*config.secrets, *recipients)
    lines += [clean(line, hidden) for line in error_lines(t, state, config.person.timezone)]
    if rejected:
        lines.append(t(CONFIG_REJECTED))
    body = [t(STATUS_BODY, name=config.person.name), "\n".join(lines) + "\n"]
    counted = state.last_proof_at == requested_at
    if counted and state.status == "armed":
        body.append(t(REQUEST_RESTARTED))
    elif counted and state.status == "disarmed" and state.deliveries:
        body.append(t(REQUEST_INTERRUPTED))
    elif state.status == "armed":
        body.append(t(REQUEST_ONLY) + "\n")
    return _to_person(config, "status", t(STATUS_SUBJECT), "\n".join(body))


def timing_values(timing: Timing) -> tuple[str, ...]:
    values = {
        name: ", ".join(map(format_duration, value)) if name == "alerts" else format_duration(value)
        for name, value in vars(timing).items()
    }
    return tuple(f"timing.{name}: {value}" for name, value in values.items())


def config_applied(config: Config, state: State | None, changed: tuple[str, ...] | None) -> Email:
    """`changed` is None if the previous configuration is not known."""
    t = translator(config.person.language)
    status = state.status if state else None
    body = t(APPLIED_BODY, name=config.person.name)
    body += "\n" + t(STATUS_TEXTS[status]) + "\n"
    if state is not None and status == "armed":
        body += t(RESTARTED, deadline=_time(config, state.deadline)) + "\n"
    if not config.recipients:
        body += "\n" + t(NO_RECIPIENT) + "\n"
    if changed is None:
        body += "\n" + t(CHANGES_UNKNOWN) + "\n"
    elif changed:
        body += _list(t(CHANGED), changed)
    body += _list(t(TIMING_VALUES), timing_values(config.timing))
    return _to_person(config, "config_applied", t(APPLIED_SUBJECT), body)


def config_error(config: Config, settings: tuple[str, ...], kind: str) -> Email:
    """`kind` is "invalid", "no_recipients" or "login_refused"."""
    t = translator(config.person.language)
    if kind == "login_refused":
        body = t(FAILED_BODY, name=config.person.name)
        return _to_person(config, "config_error", t(FAILED_SUBJECT), body)
    body = t(ERROR_BODY, name=config.person.name)
    if settings:
        body += _list(t(SETTINGS_IN_ERROR), settings)
    if kind == "no_recipients":
        body += "\n" + t(RECIPIENTS_REMOVED)
    return _to_person(config, "config_error", t(ERROR_SUBJECT), body)
