"""Structured event log. Format: data-model.md, "Event"."""

import json
import os
import re
import sys
import unicodedata
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TextIO

ERRORS = frozenset(
    {
        "mailbox_failed",
        "login_refused",
        "send_failed",
        "rehearsal_refused",
        "config_error",
        "switch_failed",
        "state_error",
        "clock_error",
    }
)
ROUTINE = frozenset({"check_started", "check_finished"})
EVENTS = (
    ERRORS
    | ROUTINE
    | {
        "armed",
        "disarmed",
        "proof_accepted",
        "confirmation_sent",
        "email_rejected",
        "alert_sent",
        "warning_sent",
        "final_started",
        "final_sent",
        "final_cancelled",
        "rehearsal_sent",
        "status_sent",
        "email_sent",
        "config_applied",
    }
)
_SUCCESS = {
    "alert": "alert_sent",
    "confirmation": "confirmation_sent",
    "status": "status_sent",
    "warning": "warning_sent",
    "final": "final_sent",
    "rehearsal": "rehearsal_sent",
}
EMAIL_TYPES = (*_SUCCESS, "interruption", "config_applied", "config_error", "dry_run")
MAX_TEXT = 300
REDACTED = "[redacted]"
REPEAT_AFTER = timedelta(days=1)


def success_event(email_type: str) -> str:
    return _SUCCESS.get(email_type, "email_sent")


def clean(text: str, secrets: Iterable[str] = ()) -> str:
    """One short line without control characters or secrets, for untrusted error texts."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(" " if unicodedata.category(c)[0] in "CZ" else c for c in text)
    # The longest first: one secret can contain another.
    for secret in sorted(secrets, key=len, reverse=True):
        letters = "".join(unicodedata.normalize("NFKC", secret).split())
        text = re.sub(r"\s*".join(map(re.escape, letters)), REDACTED, text, flags=re.I)
    text = " ".join(text.split())
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


class EventLog:
    def __init__(
        self,
        clock: Callable[[], datetime],
        path: Path | None,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
        secrets: Iterable[str] = (),
    ):
        self.clock = clock
        self.path = path
        self.stdout = stdout or sys.stdout
        self.stderr = stderr or sys.stderr
        self.secrets = tuple(secrets)
        self._written: dict[str, datetime] = {}

    def add_secrets(self, secrets: Iterable[str]) -> None:
        """Also redact these secrets, for example those of a new configuration."""
        self.secrets = tuple(dict.fromkeys((*self.secrets, *secrets)))

    def record(
        self,
        event: str,
        *,
        email_role: str | None = None,
        email_type: str | None = None,
        recipient: str | None = None,
        attempt: int | None = None,
        error: str | None = None,
        reason: str | None = None,
        folder: str | None = None,
        uid: int | None = None,
        deadline: datetime | None = None,
    ) -> None:
        if event not in EVENTS:
            raise ValueError(f"unknown event: {event}")
        if email_type is not None and email_type not in EMAIL_TYPES:
            raise ValueError(f"unknown email type: {email_type}")
        now = self.clock()
        fields = {
            "email_role": email_role,
            "email_type": email_type,
            "recipient": recipient,
            "attempt": attempt,
            "error": None if error is None else clean(error, self.secrets),
            "reason": reason,
            "folder": folder,
            "uid": uid,
            "deadline": None if deadline is None else deadline.isoformat(),
        }
        level = "error" if event in ERRORS else "info"
        line = {"time": now.isoformat(), "level": level, "event": event}
        line |= {key: value for key, value in fields.items() if value is not None}
        self._print(line)
        if self.path is None or event in ROUTINE or self._is_repetition(line, now):
            return
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(descriptor, "w", encoding="ascii") as file:
                file.write(json.dumps(line) + "\n")
        except OSError as failure:
            self._print(
                {
                    "time": now.isoformat(),
                    "level": "error",
                    "event": "state_error",
                    "error": f"events.jsonl cannot be written: {failure.strerror}",
                }
            )

    def _print(self, line: dict[str, object]) -> None:
        stream = self.stderr if line["level"] == "error" else self.stdout
        print(json.dumps(line), file=stream, flush=True)

    def _is_repetition(self, line: dict[str, object], now: datetime) -> bool:
        """The same error is written to the file at most once a day."""
        if line["level"] != "error":
            return False
        key = json.dumps({k: v for k, v in line.items() if k not in ("time", "attempt")})
        last = self._written.get(key)
        if last is not None and now - last < REPEAT_AFTER:
            return True
        self._written[key] = now
        return False
