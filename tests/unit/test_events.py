import io
import json
from datetime import timedelta

import pytest

from fakes import FakeClock
from helpers import START
from simple_dms import events as e


@pytest.fixture
def clock():
    return FakeClock(START)


@pytest.fixture
def log(tmp_path, clock):
    return e.EventLog(
        clock, tmp_path / "events.jsonl", io.StringIO(), io.StringIO(), secrets=("Blue horse",)
    )


def lines(stream):
    text = stream.read_text() if hasattr(stream, "read_text") else stream.getvalue()
    return [json.loads(line) for line in text.splitlines()]


def test_information_goes_to_stdout_and_the_file(log):
    log.record("alert_sent", email_role="monitored_person", email_type="alert", deadline=START)
    assert (
        lines(log.stdout)
        == lines(log.path)
        == [
            {
                "time": "2027-01-01T12:00:00+00:00",
                "level": "info",
                "event": "alert_sent",
                "email_role": "monitored_person",
                "email_type": "alert",
                "deadline": "2027-01-01T12:00:00+00:00",
            }
        ]
    )
    assert log.stderr.getvalue() == ""
    assert log.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("name", sorted(e.ERRORS))
def test_errors_go_to_stderr(log, name):
    log.record(name, error="refused")
    assert log.stdout.getvalue() == ""
    assert lines(log.stderr)[0]["level"] == "error"
    assert lines(log.path)[0]["event"] == name


@pytest.mark.parametrize("name", ["check_started", "check_finished"])
def test_routine_events_are_not_in_the_file(log, name):
    log.record(name)
    assert lines(log.stdout)[0]["event"] == name
    assert not log.path.exists()


def test_repeated_errors_are_written_to_the_file_once_a_day(log, clock):
    for _ in range(3):
        log.record("mailbox_failed", error="timeout", attempt=_)
        clock.advance(minutes=5)
    log.record("mailbox_failed", error="other")
    assert len(lines(log.stderr)) == 4
    assert [line["error"] for line in lines(log.path)] == ["timeout", "other"]
    clock.advance(days=1)
    log.record("mailbox_failed", error="timeout")
    assert len(lines(log.path)) == 3


def test_repeated_information_is_kept(log):
    log.record("alert_sent")
    log.record("alert_sent")
    assert len(lines(log.path)) == 2


def test_unknown_names_and_values_are_refused(log):
    with pytest.raises(ValueError):
        log.record("surprise")
    with pytest.raises(ValueError):
        log.record("email_sent", email_type="surprise")
    with pytest.raises(TypeError):
        log.record("email_sent", subject="Hello")


def test_every_type_of_email_has_a_success_event(log):
    for email_type in e.EMAIL_TYPES:
        log.record(e.success_event(email_type), email_type=email_type)
    assert len(lines(log.stdout)) == len(e.EMAIL_TYPES)
    assert e.success_event("interruption") == "email_sent"
    assert e.success_event("final") == "final_sent"


def test_hostile_texts_are_neutralized(log):
    log.record("mailbox_failed", error='bad\r\n{"event": "final_sent"}\x1b[2J\u2028é')
    raw = log.stderr.getvalue()
    assert raw.count("\n") == 1
    assert "\x1b" not in raw
    assert raw.isascii()
    error = lines(log.stderr)[0]["error"]
    assert error == 'bad {"event": "final_sent"} [2J é'


def test_long_texts_are_shortened(log):
    log.record("send_failed", error="x" * 5000)
    assert len(lines(log.stderr)[0]["error"]) <= 300


@pytest.mark.parametrize("text", ["Blue horse", "say BLUE  HORSE now", "bluehorse", "blu\ne horse"])
def test_secrets_are_redacted(log, text):
    log.record("send_failed", error=text)
    written = log.stderr.getvalue() + log.path.read_text()
    assert "horse" not in written.lower()
    assert "[redacted]" in written


def test_a_secret_cut_by_shortening_is_redacted_first():
    text = "x" * 295 + "blue horse"
    assert "blue" not in e.clean(text, ("blue horse",))


def test_a_secret_that_contains_another_is_fully_redacted():
    assert e.clean("say blue horse 42", ("blue horse", "blue horse 42")) == "say [redacted]"


def test_an_unwritable_file_does_not_stop_the_tool(tmp_path, clock):
    log = e.EventLog(clock, tmp_path / "missing" / "events.jsonl", io.StringIO(), io.StringIO())
    log.record("final_sent")
    assert lines(log.stdout)[0]["event"] == "final_sent"
    assert "events.jsonl" in log.stderr.getvalue()


def test_the_file_is_optional(clock):
    log = e.EventLog(clock, None, io.StringIO(), io.StringIO())
    log.record("rehearsal_sent")
    assert lines(log.stdout)


def test_standard_streams_by_default(clock, capsys):
    e.EventLog(clock, None).record("armed")
    assert "armed" in capsys.readouterr().out


def test_a_day_is_measured_from_the_last_written_line(log, clock):
    log.record("mailbox_failed", error="timeout")
    clock.advance(hours=23)
    log.record("mailbox_failed", error="timeout")
    clock.now += timedelta(hours=1)
    log.record("mailbox_failed", error="timeout")
    assert len(lines(log.path)) == 2
