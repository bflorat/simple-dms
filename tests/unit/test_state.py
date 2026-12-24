import json
import os
import stat
from dataclasses import fields, replace
from datetime import timedelta

import pytest

from helpers import START
from simple_dms import state as s

DAY = timedelta(days=1)


def armed(**changes):
    base = s.State(
        status="armed",
        armed_at=START,
        config_digest="d" * 64,
        countdown_started_at=START,
        deadline=START + 14 * DAY,
        last_check_at=START,
    )
    return replace(base, **changes)


FULL = armed(
    status="delivering",
    status_reason="deadline",
    last_proof_at=START,
    alerts_sent=(5 * DAY, DAY),
    first_alert_at=START,
    last_mailbox_warning_at=START,
    mailbox_positions={"INBOX": s.Position(3, 42)},
    handled_requests=(s.Request("abc", START),),
    pending_status_at=START,
    last_status_reply_at=START,
    pending_confirmation_at=START,
    pending_interruption_at=START,
    retry_mailbox_at=START,
    retry_sending_at=START,
    login_refusals=1,
    refused_logins=("reading",),
    retry_login_at=START,
    last_mailbox_success_at=START,
    last_errors={"mailbox": s.Failure("timeout", START)},
    deliveries=(
        s.Delivery("a@example.org", "sent", 1, START, None),
        s.Delivery("b@example.org", "pending", 0, None, "refused"),
    ),
)


@pytest.fixture
def store(tmp_path):
    return s.StateStore(tmp_path)


@pytest.mark.parametrize("state", [s.State(), armed(), FULL])
def test_round_trip(store, state):
    store.save(state)
    assert store.load() == state


def test_the_file_is_private_and_readable(store):
    store.save(FULL)
    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o600
    data = json.loads(store.path.read_text())
    assert data["deadline"] == "2027-01-15T12:00:00+00:00"
    assert set(data) == {f.name for f in fields(s.State)}


def test_a_missing_file_is_distinguished(store):
    with pytest.raises(s.StateMissing):
        store.load()


def corrupt(store, change):
    store.save(FULL)
    data = json.loads(store.path.read_text())
    change(data)
    store.path.write_text(json.dumps(data))


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(version=2),
        lambda d: d.pop("version"),
        lambda d: d.pop("deadline"),
        lambda d: d.update(extra=1),
        lambda d: d.update(status="unknown"),
        lambda d: d.update(status_before_failure="armed"),
        lambda d: d.update(failed_files_digest="x"),
        lambda d: d.update(armed_at=None),
        lambda d: d.update(config_digest=None),
        lambda d: d.update(countdown_started_at=None),
        lambda d: d.update(deadline=None),
        lambda d: d.update(deadline="yesterday"),
        lambda d: d.update(deadline="2027-01-15T12:00:00"),
        lambda d: d.update(deadline=5),
        lambda d: d.update(status_reason=5),
        lambda d: d.update(alerts_sent=["5"]),
        lambda d: d.update(alerts_sent=[True]),
        lambda d: d.update(login_refusals=0),
        lambda d: d.update(login_refusals=-1),
        lambda d: d.update(refused_logins=[]),
        lambda d: d.update(refused_logins=["other"]),
        lambda d: d.update(retry_login_at=None),
        lambda d: d.update(mailbox_positions=[]),
        lambda d: d.update(mailbox_positions={"INBOX": {"uidvalidity": 1}}),
        lambda d: d.update(mailbox_positions={"INBOX": {"uidvalidity": 1, "uid": "2"}}),
        lambda d: d.update(last_errors={"other": {"error": "x", "since": d["armed_at"]}}),
        lambda d: d["deliveries"][0].update(status="lost"),
        lambda d: d["deliveries"][0].update(sent_at=None),
        lambda d: d["deliveries"][0].update(attempts=-1),
        lambda d: d["deliveries"][0].update(address=None),
    ],
)
def test_inconsistent_states_are_refused(store, change):
    corrupt(store, change)
    with pytest.raises(s.StateError):
        store.load()


@pytest.mark.parametrize("content", [b"", b"{", b"[]", b"\xff"])
def test_a_corrupt_file_is_an_error_not_a_missing_state(store, content):
    store.path.write_bytes(content)
    with pytest.raises(s.StateError):
        store.load()


def test_an_unreadable_file_is_an_error(store):
    store.path.mkdir()
    with pytest.raises(s.StateError):
        store.load()


def test_a_failed_state_needs_its_reason_and_origin(store):
    failed = armed(
        status="failed",
        status_reason="login",
        status_before_failure="armed",
        failed_files_digest="x",
    )
    store.save(failed)
    assert store.load() == failed
    for change in (
        {"status_reason": None},
        {"status_before_failure": None},
        {"failed_files_digest": None},
        {"status_before_failure": "failed"},
    ):
        with pytest.raises(s.StateError):
            store.save(replace(failed, **change))


def test_an_invalid_state_is_never_written(store):
    store.save(armed())
    with pytest.raises(s.StateError):
        store.save(armed(deadline=None))
    assert store.load() == armed()


@pytest.mark.parametrize("step", ["write", "fsync", "replace"])
def test_an_interrupted_write_keeps_the_previous_state(store, monkeypatch, step):
    store.save(armed())

    def interrupted(*args, **kwargs):
        raise OSError("power cut")

    monkeypatch.setattr(s.os, step, interrupted)
    with pytest.raises(OSError, match="power cut"):
        store.save(FULL)
    monkeypatch.undo()
    assert store.load() == armed()
    assert [p.name for p in store.path.parent.iterdir()] == ["state.json"]


def test_a_partial_write_is_completed(store, monkeypatch):
    write = os.write
    monkeypatch.setattr(s.os, "write", lambda fd, data: write(fd, data[:10]))
    store.save(FULL)
    assert store.load() == FULL


def test_only_one_holder_of_the_lock(tmp_path):
    waits = []
    elapsed = iter(range(0, 1000, 20))
    with (
        s.lock(tmp_path),
        pytest.raises(s.LockTimeout),
        s.lock(tmp_path, sleep=waits.append, monotonic=lambda: next(elapsed)),
    ):
        pass  # pragma: no cover - never reached
    assert waits
    with s.lock(tmp_path):
        pass


def test_the_lock_is_obtained_when_it_is_released(tmp_path):
    first = s.lock(tmp_path)
    first.__enter__()
    with s.lock(tmp_path, sleep=lambda _: first.__exit__(None, None, None)):
        pass
