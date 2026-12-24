"""Repeats checks until the process is asked to stop."""

import threading
from datetime import timedelta
from typing import Protocol


class Repeated(Protocol):
    @property
    def interval(self) -> timedelta: ...

    def run(self) -> int: ...


def repeat(checker: Repeated, stop: threading.Event) -> None:
    """Expected errors are logged by the check itself. An unexpected one ends the process, and
    Kubernetes restarts it."""
    while not stop.is_set():
        checker.run()
        stop.wait(checker.interval.total_seconds())
