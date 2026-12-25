"""Configuration changes: data-model.md, "Active configuration"."""

from datetime import timedelta

import pytest

from helpers import SECRET_1, SECRET_2, SECRET_3, START, settings, to_toml, toml

DAY = timedelta(days=1)
NEW_PASSWORD = "another-password"
ALEX = "alex@example.org"


@pytest.fixture
def armed(world):
    world.arm()
    world.clock.advance(days=3)
    world.check()
    return world


def refuse(world, kind="reading", password=NEW_PASSWORD):
    server = world.mailbox if kind == "reading" else world.mail
    server.refused_passwords.add(password)


def restarted(world):
    return (
        world.state.countdown_started_at == world.clock.now
        and world.state.deadline == world.clock.now + world.checker.config.timing.countdown
    )


# --- Before the first arming --------------------------------------------------------------------


def test_the_first_configuration_is_prepared_before_arming(world):
    world.deploy(recipients=None)
    assert world.check() == 4  # no state yet
    assert world.titles() == ["[simple-dms] New configuration in use"]
    assert "No recipient" in world.body()
    assert world.record["active_digest"] == world.record["notified_digest"]
    world.check(minutes=5)
    assert len(world.mail.sent) == 1


def test_a_first_invalid_configuration_is_only_logged(world):
    world.deploy(timing__countdown="0d")
    assert world.check() == 3
    assert world.mail.sent == []
    assert "timing.countdown" in world.logged("config_error")[0]["error"]


def test_a_refused_login_before_arming_is_not_repeated(world):
    world.deploy()
    world.check()
    world.mail.sent.clear()
    refuse(world)
    world.deploy(service_account__password=NEW_PASSWORD)
    world.check(minutes=5)
    assert world.titles() == ["[simple-dms] The switch has failed"]
    assert not (world.state_dir / "state.json").exists()
    logins = world.mailbox.logins, world.mail.logins
    for _ in range(3):
        world.check(hours=1)
    world.restart()
    world.check(hours=1)
    assert (world.mailbox.logins, world.mail.logins) == logins


def test_a_refused_first_configuration_cannot_be_emailed(world):
    refuse(world)
    world.deploy(service_account__password=NEW_PASSWORD)
    assert world.check() == 3
    world.check(minutes=5)
    assert world.mailbox.logins == 1
    assert world.mail.logins == 0


def test_a_notification_before_arming_waits_after_a_failure(world):
    world.deploy()
    world.mail.errors[ALEX] = "451 later"
    world.check()
    logins = world.mail.logins
    world.check(minutes=1)
    assert world.mail.logins == logins
    world.mail.errors.clear()
    world.check(minutes=5)
    assert len(world.titles()) == 1


# --- Valid changes ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"timing__countdown": "30d"},
        {"timing__countdown": "7d"},
        {"timing__check_interval": "1m"},
        {"monitored_person__name": "Alexis"},
        {"monitored_person__secret": "green horse"},
        {"recipients": [{"address": "new@example.org"}]},
        {"final__subject": "Read me"},
        {"mailbox__max_email_size": "1MiB"},
        {"pdf": b"%PDF another message"},
    ],
)
def test_every_valid_change_restarts_the_countdown(armed, changes):
    armed.deploy(**changes)
    armed.check(minutes=1)
    assert restarted(armed)
    assert armed.state.alerts_sent == ()
    assert armed.titles() == ["[simple-dms] New configuration in use"]
    assert "countdown has restarted" in armed.body()
    assert next(iter(changes)).replace("__", ".").replace("pdf", "final.pdf") in armed.body()
    armed.check(minutes=5)
    assert len(armed.mail.sent) == 1
    assert not restarted(armed)


def test_new_settings_are_used_at_once(armed):
    armed.deploy(timing__check_interval="1m", monitored_person__address="new@example.org")
    armed.check(minutes=1)
    assert armed.checker.interval == timedelta(minutes=1)
    assert armed.titles("new@example.org")


def test_identical_files_change_nothing(armed):
    before = armed.state.deadline
    armed.deploy()
    armed.check(minutes=5)
    assert armed.state.deadline == before
    assert armed.mail.sent == []


def test_a_change_after_the_deadline_requires_a_new_alert_and_notice(armed):
    armed.mail.errors["sam@example.org"] = "x"
    armed.until_deadline()
    armed.mail.sent.clear()
    armed.mail.errors.clear()
    armed.deploy(timing__countdown="2d", timing__alerts=["1d"])
    armed.check(minutes=1)
    assert armed.finals() == []
    armed.check(days=1)
    assert armed.finals() == []
    armed.check(days=1)
    assert len(armed.finals()) == 2


def test_a_change_while_disarmed_starts_nothing(armed):
    armed.run("disarm")
    armed.deploy(timing__countdown="30d", recipients=None)
    armed.check(minutes=5)
    assert armed.state.status == "disarmed"
    assert "restarted" not in armed.body()


def test_a_change_during_delivery_does_not_stop_it(armed):
    armed.until_deadline()
    armed.mail.errors["kim@example.org"] = "451 later"
    armed.check()
    armed.mail.errors.clear()
    armed.deploy(timing__minimum_notice="10d")
    armed.check(minutes=5)
    assert armed.state.status == "delivered"
    assert armed.finals() == ["sam@example.org", "kim@example.org"]


def test_an_interruption_between_the_two_writes_neither_skips_nor_repeats_the_restart(
    armed, monkeypatch
):
    from simple_dms.state import StateStore

    class PowerCut(BaseException):
        pass

    def cut(*_):
        raise PowerCut

    armed.deploy(timing__countdown="30d")
    with monkeypatch.context() as patch:
        patch.setattr(StateStore, "save", cut)
        with pytest.raises(PowerCut):
            armed.check(minutes=1)
    armed.restart()
    armed.check(minutes=5)
    assert restarted(armed)
    deadline = armed.state.deadline
    armed.restart()
    armed.check(minutes=5)
    assert armed.state.deadline == deadline


def test_the_list_of_changes_is_lost_after_a_restart(armed):
    armed.mail.errors[ALEX] = "451 later"
    armed.deploy(timing__countdown="30d")
    armed.check(minutes=1)
    armed.mail.errors.clear()
    armed.restart()
    armed.check(minutes=5)
    assert armed.titles() == ["[simple-dms] New configuration in use"]
    assert "not available" in armed.body()


def test_a_change_waits_for_a_right_clock(armed):
    now = armed.clock.now
    armed.deploy(timing__countdown="30d")
    armed.clock.advance(days=-1)
    assert armed.check() == 4
    assert armed.state.deadline == START + 14 * DAY
    assert armed.mail.sent == []
    armed.clock.now = now
    armed.check(minutes=1)
    assert armed.state.deadline == armed.clock.now + 30 * DAY


# --- Invalid changes ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("deployment", "setting"),
    [
        ({"timing__countdown": "0d"}, "timing.countdown"),
        ({"raw": b"\xff"}, "config.toml"),
        ({"pdf": None}, "final.pdf"),
        ({"check": b"{}"}, "final.check"),
        ({"pdf": b"damaged", "check": "good"}, "final.pdf"),
        ({"raw": to_toml(settings() | {"passphrase": SECRET_2}).encode()}, "passphrase"),
        ({"recipients": None}, "recipients"),
    ],
)
def test_an_invalid_change_keeps_the_previous_configuration(armed, deployment, setting):
    if deployment.get("check") == "good":
        deployment = deployment | {"check": (armed.config_dir / "final.check").read_bytes()}
    deadline = armed.state.deadline
    armed.deploy(**deployment)
    assert armed.check(minutes=1) == 0
    assert armed.titles() == ["[simple-dms] Configuration error"]
    assert setting in armed.body()
    assert SECRET_2 not in armed.body()
    assert armed.state.deadline == deadline
    assert setting in armed.state.last_errors["config"].error
    assert armed.record["rejected_digest"] == armed.record["notified_digest"]
    armed.restart()
    armed.check(minutes=5)
    assert len(armed.mail.sent) == 1
    assert len(armed.logged("config_error")) == 1
    armed.until_deadline()
    armed.check()
    assert armed.finals() == ["sam@example.org", "kim@example.org"]


def test_removing_all_recipients_explains_what_to_do(armed):
    armed.deploy(recipients=None)
    armed.check(minutes=1)
    assert "previous recipients will still receive" in armed.body()


def test_removing_all_recipients_is_accepted_after_disarming(armed):
    armed.deploy(recipients=None)
    armed.check(minutes=1)
    armed.run("disarm")
    armed.check(minutes=5)
    assert armed.titles()[-1] == "[simple-dms] New configuration in use"
    assert armed.record["rejected_digest"] is None


def test_removing_all_recipients_during_delivery_is_refused(armed):
    armed.until_deadline()
    armed.mail.errors["kim@example.org"] = "451 later"
    armed.check()
    armed.mail.errors.clear()
    armed.deploy(recipients=None)
    armed.check(minutes=5)
    assert armed.state.status == "delivered"
    assert "kim@example.org" in armed.finals()


def test_recipients_are_required_when_the_state_cannot_be_read(armed):
    (armed.state_dir / "state.json").write_text("{")
    armed.deploy(recipients=None)
    assert armed.check(minutes=5) == 4
    assert armed.record["rejected_digest"]


def test_the_error_email_is_retried(armed):
    armed.mail.errors[ALEX] = "451 later"
    armed.deploy(timing__countdown="0d")
    armed.check(minutes=1)
    armed.mail.errors.clear()
    armed.restart()
    armed.check(minutes=5)
    assert armed.titles() == ["[simple-dms] Configuration error"]
    assert "timing.countdown" in armed.body()


def test_returning_to_the_previous_files_ends_the_error(armed):
    deadline = armed.state.deadline
    armed.deploy(timing__countdown="0d")
    armed.check(minutes=1)
    armed.deploy()
    armed.check(minutes=1)
    assert armed.record["rejected_digest"] is None
    assert "config" not in armed.state.last_errors
    assert armed.state.deadline == deadline
    assert len(armed.mail.sent) == 1


# --- Failed switch ------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["reading", "sending"])
def test_a_refused_login_makes_the_switch_failed(armed, kind):
    refuse(armed, kind)
    armed.deploy(service_account__password=NEW_PASSWORD)
    assert armed.check(minutes=1) == 3
    state = armed.state
    assert (state.status, state.status_before_failure) == ("failed", "armed")
    assert state.status_reason
    assert armed.titles() == ["[simple-dms] The switch has failed"]
    for name in ("switch_failed", "login_refused", "config_error"):
        assert armed.logged(name)
    logins = armed.mailbox.logins, armed.mail.logins
    modified = (armed.state_dir / "state.json").stat().st_mtime_ns
    armed.restart()
    for _ in range(30):
        assert armed.check(days=1) == 3
    assert (armed.mailbox.logins, armed.mail.logins) == logins
    assert (armed.state_dir / "state.json").stat().st_mtime_ns == modified
    assert len(armed.mail.sent) == 1


def test_the_reason_of_the_failure_replaces_an_older_error(armed):
    armed.deploy(timing__countdown="0d")
    armed.check(minutes=1)
    refuse(armed)
    armed.deploy(service_account__password=NEW_PASSWORD)
    armed.check(minutes=1)
    failure = armed.state.last_errors["config"]
    assert failure.error == armed.state.status_reason
    assert failure.since == armed.clock.now
    assert "timing.countdown:" not in armed.run("status")[1].partition("Durations")[0]
    armed.deploy(timing__countdown="0d")
    armed.check(minutes=1)
    failure = armed.state.last_errors["config"]
    assert failure.error == armed.state.status_reason
    assert "timing.countdown" in failure.error
    armed.deploy()
    armed.check(minutes=1)
    assert armed.state.status == "armed"
    assert "config" not in armed.state.last_errors


def test_the_warning_is_attempted_only_once(armed):
    refuse(armed)
    armed.mail.errors[ALEX] = "451 later"
    armed.deploy(service_account__password=NEW_PASSWORD)
    armed.check(minutes=1)
    armed.mail.errors.clear()
    armed.restart()
    armed.check(minutes=5)
    assert armed.mail.sent == []
    assert armed.record["notified_digest"] == armed.record["rejected_digest"]


@pytest.fixture(params=["armed", "disarmed", "delivering", "delivered"])
def failed(armed, request):
    """A failed switch, from each previous status."""
    if request.param == "disarmed":
        armed.run("disarm")
    elif request.param in ("delivering", "delivered"):
        armed.until_deadline()
        if request.param == "delivering":
            armed.mail.errors["kim@example.org"] = "451 later"
        armed.check()
        armed.mail.errors.clear()
    refuse(armed)
    armed.deploy(service_account__password=NEW_PASSWORD)
    armed.check(minutes=5)
    assert armed.state.status_before_failure == request.param
    armed.mail.sent.clear()
    armed.before = request.param
    return armed


@pytest.mark.parametrize("password", [SECRET_3, "third-password"])
def test_other_valid_files_end_the_failure(failed, password):
    failed.deploy(service_account__password=password)
    failed.check(hours=1)
    state = failed.state
    expected = "delivered" if failed.before == "delivering" else failed.before
    assert state.status == expected
    assert state.failed_files_digest is None
    assert "New configuration in use" in failed.titles()[0]
    if failed.before == "armed":
        assert restarted(failed)
    if failed.before == "delivering":
        assert failed.finals() == ["kim@example.org"]


def test_arming_ends_the_failure(failed):
    failed.mailbox.refused_passwords.clear()
    assert failed.run("arm")[0] == 0
    assert failed.state.status == "armed"
    failed.check(minutes=5)
    assert failed.state.status == "armed"


def test_arming_is_refused_while_the_login_is(failed):
    assert failed.run("arm")[0] == 1
    assert failed.state.status == "failed"


def test_disarming_a_failed_switch(failed):
    assert failed.run("disarm")[0] == 0
    assert (failed.state.status, failed.state.status_before_failure) == ("failed", "disarmed")
    failed.deploy()
    failed.check(hours=1)
    assert failed.state.status == "disarmed"


def test_files_without_recipients_after_a_failure(failed):
    failed.deploy(recipients=None)
    failed.check(hours=1)
    refused = failed.before in ("armed", "delivering")
    assert failed.state.status == ("failed" if refused else failed.before)


def test_a_second_refusal_sends_no_email(failed):
    refuse(failed, password="third-password")
    failed.deploy(service_account__password="third-password")
    digest = failed.state.failed_files_digest
    assert failed.check(hours=1) == 3
    assert failed.state.failed_files_digest != digest
    assert failed.mail.sent == []
    logins = failed.mailbox.logins
    failed.check(hours=1)
    assert failed.mailbox.logins == logins


def test_a_failed_switch_waits_for_an_unreachable_server(failed):
    failed.mailbox.error = "unreachable"
    failed.deploy()
    assert failed.check(hours=1) == 3
    logins = failed.mailbox.logins
    failed.check(minutes=1)
    assert failed.mailbox.logins == logins
    failed.mailbox.error = None
    failed.check(minutes=4)
    assert failed.state.status != "failed"


def test_a_failed_switch_ignores_a_wrong_clock(failed):
    modified = (failed.state_dir / "state.json").stat().st_mtime_ns
    failed.clock.advance(days=-60)
    assert failed.check() == 4
    assert (failed.state_dir / "state.json").stat().st_mtime_ns == modified


# --- No usable files ----------------------------------------------------------------------------


def lose_everything(world):
    world.deploy(raw=b"broken", pdf=None, check=b"x")
    for path in world.active_dir.iterdir():
        path.write_bytes(b"damaged")


def test_no_usable_files_fail_only_after_two_minutes(armed):
    lose_everything(armed)
    assert armed.check(minutes=1) == 3
    assert armed.state.status == "armed"
    assert armed.check(seconds=119) == 3
    assert armed.state.status == "armed"
    assert armed.check(seconds=1) == 3
    assert armed.state.status == "failed"
    assert armed.logged("switch_failed")
    assert armed.mail.sent == []


def test_an_older_error_does_not_shorten_the_delay(armed):
    armed.deploy(timing__countdown="0d")
    armed.check(minutes=1)
    lose_everything(armed)
    armed.check(days=1)
    assert armed.state.status == "armed"


def test_a_copy_that_appears_late_is_used(armed):
    """Kubernetes can take a minute to show an updated Secret in the pod."""
    armed.kube_delayed = True
    armed.deploy(timing__countdown="30d")
    armed.check(minutes=1)
    armed.deploy(timing__countdown="0d")
    armed.check(seconds=30)
    assert armed.state.status == "armed"
    armed.refresh_copy()
    assert armed.check(minutes=1) == 0
    assert armed.checker.config.timing.countdown == 30 * DAY
    assert armed.state.status == "armed"


def test_valid_files_end_a_failure_without_usable_files(armed):
    lose_everything(armed)
    armed.check(minutes=1)
    armed.check(minutes=2)
    armed.deploy()
    armed.check(minutes=5)
    assert armed.state.status == "armed"
    assert restarted(armed)


def test_an_unreachable_server_is_not_a_missing_configuration(armed):
    """The new files may be valid: they are tested again instead of failing."""
    for path in armed.active_dir.iterdir():
        path.unlink()
    armed.mailbox.error = "unreachable"
    armed.deploy(timing__countdown="30d")
    for _ in range(3):
        armed.check(minutes=5)
        assert armed.state.status == "armed"
    armed.mailbox.error = None
    armed.check(minutes=5)
    assert armed.checker.config.timing.countdown == 30 * DAY


# --- Temporary failures -------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["reading", "sending"])
def test_an_unreachable_server_does_not_reject_the_change(armed, kind):
    if kind == "reading":
        armed.mailbox.error = "unreachable"
    else:
        armed.mail.errors["*"] = "unreachable"
    armed.deploy(timing__countdown="30d")
    armed.check(minutes=1)
    assert armed.state.deadline == START + 14 * DAY
    assert armed.record["rejected_digest"] is None
    assert "config" in armed.state.last_errors
    armed.mailbox.error = None
    armed.mail.errors.clear()
    armed.check(minutes=1)
    assert armed.state.deadline == START + 14 * DAY
    armed.check(minutes=4)
    assert restarted(armed)
    assert "config" not in armed.state.last_errors


def test_a_copy_that_cannot_be_saved_is_retried(armed):
    armed.kube_error = "the Kubernetes API answered 403"
    armed.deploy(timing__countdown="30d")
    armed.check(minutes=1)
    assert restarted(armed)
    assert "403" in armed.state.last_errors["config"].error
    saves = armed.saves
    armed.check(minutes=1)
    assert armed.saves == saves
    armed.kube_error = None
    armed.check(minutes=5)
    assert armed.saves == saves + 1
    assert "config" not in armed.state.last_errors
    armed.check(minutes=5)
    assert armed.saves == saves + 1


# --- Storage ------------------------------------------------------------------------------------


@pytest.mark.parametrize("content", [b"{", b"[]", b'{"active_digest": 5}'])
def test_a_damaged_record_is_rebuilt(armed, content):
    deadline = armed.state.deadline
    (armed.state_dir / "active.json").write_bytes(content)
    armed.check(minutes=5)
    assert armed.state.deadline == deadline
    assert armed.record["active_digest"]


def test_the_volume_contains_no_secret(armed):
    armed.deploy(monitored_person__secret="green horse")
    armed.check(minutes=1)
    armed.deploy(timing__countdown="0d")
    armed.check(minutes=1)
    refuse(armed)
    armed.deploy(service_account__password=NEW_PASSWORD)
    armed.check(minutes=1)
    stored = b"".join(path.read_bytes() for path in armed.state_dir.iterdir())
    printed = (armed.stdout.getvalue() + armed.stderr.getvalue()).encode()
    for secret in (SECRET_1, SECRET_2, SECRET_3, NEW_PASSWORD, "green horse"):
        assert secret.encode() not in stored + printed


def test_a_copy_made_with_older_rules_is_not_used(armed, monkeypatch):
    """After an update of the tool, files that are no longer valid are not usable."""
    from simple_dms import active
    from simple_dms.config import ConfigError, Problem

    def refused(*_):
        raise ConfigError([Problem("no longer valid", setting="timing")])

    monkeypatch.setattr(active, "parse", refused)
    armed.restart()
    assert armed.check(minutes=1) == 3
    assert armed.check(minutes=3) == 3
    assert armed.state.status == "failed"


def test_toml_helper():
    assert toml() != toml(timing__countdown="1d")
