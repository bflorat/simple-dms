import threading
from datetime import timedelta

import pytest

from simple_dms.loop import repeat


class FakeChecker:
    def __init__(self, stop, results):
        self.interval = timedelta(minutes=5)
        self.stop, self.results = stop, list(results)
        self.runs = 0

    def run(self):
        self.runs += 1
        result = self.results.pop(0)
        if not self.results:
            self.stop.set()
        if isinstance(result, Exception):
            raise result
        return result


class Stop(threading.Event):
    def __init__(self):
        super().__init__()
        self.waits = []

    def wait(self, timeout=None):
        self.waits.append(timeout)
        return self.is_set()


def test_checks_are_repeated_at_the_configured_interval_despite_errors():
    stop = Stop()
    checker = FakeChecker(stop, [0, 1, 3, 4, 5, 0])
    repeat(checker, stop)
    assert checker.runs == 6
    assert stop.waits == [300.0] * 6


def test_a_new_interval_is_used_at_once():
    stop = Stop()
    checker = FakeChecker(stop, [0, 0])
    checker.interval = timedelta(seconds=30)
    repeat(checker, stop)
    assert stop.waits == [30.0, 30.0]


def test_an_unexpected_error_ends_the_process():
    with pytest.raises(KeyError):
        repeat(FakeChecker(Stop(), [0, KeyError("bug"), 0]), Stop())


def test_nothing_runs_after_a_termination():
    stop = Stop()
    stop.set()
    checker = FakeChecker(stop, [0])
    repeat(checker, stop)
    assert checker.runs == 0
