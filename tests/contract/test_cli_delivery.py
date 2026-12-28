"""init, seal, arm, check and run: contracts/cli.md."""

import re
import shutil
import signal
import stat
import threading
from datetime import timedelta
from importlib.metadata import version
from io import BytesIO

import pytest
from pypdf import PdfReader

from helpers import SECRET_1, SECRET_2, SECRET_3, START, toml
from simple_dms import cli, sealed
from simple_dms import config as c

DAY = timedelta(days=1)

# --- General --------------------------------------------------------------------------------------


@pytest.mark.parametrize("arguments", [[], ["unknown"], ["seal"], ["status", "--unknown"]])
def test_invalid_usage(world, arguments, capsys):
    with pytest.raises(SystemExit) as error:
        world.run(*arguments)
    assert error.value.code == 2
    assert "usage" in capsys.readouterr().err


@pytest.mark.parametrize("option", ["--help", "--version"])
def test_help_and_version(world, option, capsys):
    with pytest.raises(SystemExit) as error:
        world.run(option)
    assert error.value.code == 0
    assert "simple-dms" in capsys.readouterr().out


def test_the_directories_come_from_the_environment(tmp_path, capsys):
    environment = {
        "SIMPLE_DMS_CONFIG_DIR": str(tmp_path / "a"),
        "SIMPLE_DMS_ACTIVE_DIR": str(tmp_path / "b"),
        "SIMPLE_DMS_STATE_DIR": str(tmp_path / "c"),
    }
    services = cli.default_services(environment)
    assert (services.config_dir.name, services.active_dir.name, services.state_dir.name) == (
        "a", "b", "c",
    )  # fmt: skip
    assert services.clock().tzinfo is not None
    config = c.parse(toml())
    assert services.mailbox(config).config is config
    assert services.transport(config.account).account is config.account
    defaults = cli.default_services({})
    assert str(defaults.config_dir) == "/etc/simple-dms"
    assert str(defaults.active_dir) == "/etc/simple-dms-active"
    assert str(defaults.state_dir) == "/var/lib/simple-dms"


def test_the_program_uses_the_real_environment(tmp_path, monkeypatch, capsys):
    for name in ("CONFIG", "ACTIVE", "STATE"):
        monkeypatch.setenv(f"SIMPLE_DMS_{name}_DIR", str(tmp_path))
    assert cli.main(["init"]) == 0
    assert (tmp_path / "config.toml").exists()
    assert "config.toml" in capsys.readouterr().out
    assert cli.main(["seal", "missing.txt"]) == 3  # no terminal


# --- init -----------------------------------------------------------------------------------------


def test_init_creates_a_private_example(world):
    assert world.run("init")[0] == 0
    path = world.config_dir / "config.toml"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    config = c.parse(path.read_bytes())
    assert config.timing == c.Timing()
    assert "#" in path.read_text()


def test_init_never_overwrites(world):
    path = world.config_dir / "config.toml"
    path.write_text("mine")
    code, out, _ = world.run("init")
    assert code == 0
    assert f"{path} already exists" in out
    assert path.read_text() == "mine"
    before = overlay_files(world)
    code, out, err = world.run("init")
    assert (code, out) == (1, "")
    assert all(name in err for name in ("base", "kustomization.yaml", "config.toml"))
    assert overlay_files(world) == before


def overlay_files(world):
    return {
        str(path.relative_to(world.config_dir)): path.read_bytes()
        for path in world.config_dir.rglob("*")
        if path.is_file()
    }


def test_init_creates_the_manifests(world):
    code, out, err = world.run("init")
    assert (code, err) == (0, "")
    assert all(name in out for name in ("base", "kustomization.yaml", "config.toml"))
    files = overlay_files(world)
    overlay = files["kustomization.yaml"].decode()
    assert f'newTag: "{version("simple-dms")}"' in overlay
    assert "VERSION" not in overlay
    assert "  - base\n" in overlay
    base = files["base/kustomization.yaml"].decode()
    listed = {f"base/{name}" for name in re.findall(r"- (\w[\w-]*\.yaml)", base)}
    assert listed == {name for name in files if name.startswith("base/")} - {
        "base/kustomization.yaml"
    }


def test_init_after_an_upgrade_replaces_only_the_deleted_base(world):
    assert world.run("init")[0] == 0
    before = overlay_files(world)
    for name in ("kustomization.yaml", "config.toml"):
        (world.config_dir / name).write_text("mine")
    shutil.rmtree(world.config_dir / "base")
    code, out, _ = world.run("init")
    assert code == 0
    assert "base was created" in out
    mine = {"kustomization.yaml": b"mine", "config.toml": b"mine"}
    assert overlay_files(world) == before | mine


def test_init_in_a_missing_directory(world):
    world.config_dir.rmdir()
    assert world.run("init")[0] == 1


# --- seal -----------------------------------------------------------------------------------------


@pytest.fixture
def message(world, tmp_path):
    world.deploy()
    path = tmp_path / "message.txt"
    path.write_text("Dear Sam, the key is under the blue pot. Ça va ?\n")
    return str(path)


def seal(world, path, *options, secrets=(SECRET_2, SECRET_2)):
    return world.run("seal", path, *options, secrets=secrets)


def test_seal_writes_the_pdf_and_its_check_file(world, message):
    code, out, err = seal(world, message)
    assert (code, err) == (0, "")
    pdf = (world.config_dir / "final.pdf").read_bytes()
    check = (world.config_dir / "final.check").read_bytes()
    sealed.verify_checksum(pdf, check)
    assert sealed.matches_passphrase(pdf, check, SECRET_2)
    text = PdfReader(BytesIO(pdf), password=SECRET_2).pages[0].extract_text()
    assert "blue pot" in text
    assert "message.txt" in out  # reminder: the original is not deleted
    for name in ("final.pdf", "final.check"):
        assert stat.S_IMODE((world.config_dir / name).stat().st_mode) == 0o600
    everything = b"".join(p.read_bytes() for p in world.config_dir.iterdir()) + out.encode()
    assert SECRET_2.encode() not in everything
    assert b"blue pot" not in everything
    assert not any(SECRET_2 in question for question in world.questions)


def test_seal_can_write_elsewhere(world, message, tmp_path):
    before = (world.config_dir / "final.pdf").read_bytes()
    assert seal(world, message, "--output", str(tmp_path / "other.pdf"))[0] == 0
    sealed.verify_checksum(
        (tmp_path / "other.pdf").read_bytes(), (tmp_path / "final.check").read_bytes()
    )
    assert (world.config_dir / "final.pdf").read_bytes() == before


def unchanged(world, before):
    return {p.name: p.read_bytes() for p in world.config_dir.iterdir()} == before


@pytest.mark.parametrize(
    ("prepare", "code", "text"),
    [
        (lambda w, p: setattr(w, "terminal", False), 3, "terminal"),
        (lambda w, p: w.environment.update(KUBERNETES_SERVICE_HOST="10.0.0.1"), 3, "computer"),
        (lambda w, p: w.deploy(timing__countdown="0d"), 3, "timing.countdown"),
        (lambda w, p: p.write_bytes(b"\xff\xfe"), 1, "UTF-8"),
        (lambda w, p: p.unlink(), 1, "message.txt"),
        (lambda w, p: p.write_text(" \n"), 1, "empty"),
        (lambda w, p: p.write_text("a 😀 b مرحبا"), 1, "😀"),
        (lambda w, p: w.deploy(final__extra_fonts=["missing.ttf"]), 1, "missing.ttf"),
    ],
)
def test_seal_refuses_before_asking_for_the_passphrase(world, message, prepare, code, text):
    from pathlib import Path

    prepare(world, Path(message))
    before = {p.name: p.read_bytes() for p in world.config_dir.iterdir()}
    result, _, err = seal(world, message)
    assert result == code
    assert text in err
    assert world.questions == []
    assert unchanged(world, before)


@pytest.mark.parametrize("command", [["arm"], ["disarm"], ["status"], ["seal", "x"]])
@pytest.mark.parametrize("secret", [SECRET_1, SECRET_2, SECRET_3])
def test_no_command_accepts_a_secret_as_an_argument(world, command, secret, capsys):
    with pytest.raises(SystemExit):
        world.run(*command, "--passphrase", secret)


def test_refused_characters_are_named(world, message, tmp_path):
    (tmp_path / "message.txt").write_text("a\x1b\u202e")
    code, _, err = seal(world, message)
    assert code == 1
    assert "U+001B" in err
    assert "U+202E" in err
    assert "\x1b" not in err


def test_two_different_values_are_refused(world, message):
    code, _, err = seal(world, message, secrets=(SECRET_2, SECRET_2 + "x"))
    assert code == 1
    assert SECRET_2 not in err


@pytest.mark.parametrize(
    ("passphrase", "words"),
    [
        ("Ab1 Cd2 Ef3 Gh4", ["16"]),
        ("Seven green boats crossé 4", ["accent"]),
        ("Aa1 Aa1 Aa1 Aa1 Aa1", ["8 different"]),
        ("seven green boats cross", ["three"]),
        ("My friend ALEX has 4 boats", ["name"]),
        ("Write to SAM@example.org 4", ["address"]),
        ("My blue horse has 4 boats", ["another secret"]),
        ("aaaa", ["16", "8 different", "three"]),
        ("The switch is ARMED. 4", []),
    ],
)
def test_every_broken_rule_is_listed(world, message, passphrase, words):
    code, _, err = seal(world, message, secrets=(passphrase, passphrase))
    assert (code != 0) == bool(words)
    assert all(word in err for word in words)
    assert passphrase not in err


def test_a_passphrase_present_in_a_text_of_the_tool_is_refused(world, message):
    text = "Open it with a web browser or any PDF reader."
    assert seal(world, message, secrets=(text, text))[0] == 1


def test_a_passphrase_present_in_a_note_is_refused(world, message):
    world.deploy(recipients=[{"address": "sam@example.org", "note": f"Use {SECRET_2}"}])
    code, _, err = seal(world, message)
    assert code == 1
    assert "recipients[1].note" in err


def test_a_pdf_that_is_too_large_is_refused(world, message, monkeypatch):
    monkeypatch.setattr(sealed, "MAX_PDF_SIZE", 1000)
    before = {p.name: p.read_bytes() for p in world.config_dir.iterdir()}
    code, _, err = seal(world, message)
    assert code == 1
    assert "KiB" in err
    assert unchanged(world, before)


def test_the_output_must_be_writable(world, message):
    assert seal(world, message, "--output", "/nonexistent/x.pdf")[0] == 1


def test_an_extra_font_is_relative_to_the_configuration(world, message):
    (world.config_dir / "extra.ttf").write_bytes(sealed.FONT.read_bytes())
    world.deploy(final__extra_fonts=["extra.ttf"])
    assert seal(world, message)[0] == 0


# --- arm ------------------------------------------------------------------------------------------


def test_the_first_arming(world):
    world.mailbox.read_folders = ("INBOX", "Junk")
    world.deploy()
    code, out, err = world.run("arm", answers=["y"])
    assert (code, err) == (0, "")
    assert len(world.questions) == 1  # no state is stored: confirm that this is expected
    state = world.state
    assert state.status == "armed"
    assert state.armed_at == state.countdown_started_at == state.last_check_at == START
    assert state.deadline == START + 14 * DAY
    assert "2027-01-15T13:00:00+01:00" in out
    assert "2027-01-10T13:00:00+01:00" in out
    assert stat.S_IMODE((world.state_dir / "state.json").stat().st_mode) == 0o600
    assert world.logged("armed")
    assert world.record["active_digest"] == state.config_digest
    assert (world.active_dir / "config.toml").exists()


@pytest.mark.parametrize("answers", [["n"], [""], []])
def test_arming_without_confirmation(world, answers):
    world.deploy()
    code, _, _ = world.run("arm", answers=answers)
    assert code == 1
    assert not (world.state_dir / "state.json").exists()


@pytest.mark.parametrize(
    ("deployment", "code", "text"),
    [
        ({"timing__countdown": "0d"}, 3, "timing.countdown"),
        ({"recipients": None}, 3, "recipient"),
        ({"pdf": None}, 3, "final.pdf"),
        ({"check": b"{}"}, 3, "final.check"),
        ({"final__subject": "Blue Horse"}, 3, "final.subject"),
        ({"monitored_person__name": SECRET_3}, 3, "monitored_person.name"),
        ({"monitored_person__secret": "proof of life"}, 3, "monitored_person.secret"),
    ],
)
def test_arm_refuses_an_invalid_configuration(world, deployment, code, text):
    world.deploy(**deployment)
    result, _, err = world.run("arm", answers=["y"])
    assert result == code
    assert text in err
    assert world.mailbox.logins == world.mail.logins == 0


@pytest.mark.parametrize("problem", ["reading", "sending", "refused reading", "refused sending"])
def test_arm_refuses_when_the_mail_server_fails(world, problem):
    world.deploy()
    if problem == "reading":
        world.mailbox.error = "down"
    elif problem == "sending":
        world.mail.errors["*"] = "down"
    else:
        server = world.mailbox if "reading" in problem else world.mail
        server.refused_passwords.add(SECRET_3)
    code, _, err = world.run("arm", answers=["y"])
    assert code == 1
    assert err
    assert not (world.state_dir / "state.json").exists()


def test_arm_refuses_exposed_files(world):
    world.deploy()
    (world.config_dir / "config.toml").chmod(0o644)
    code, _, err = world.run("arm", answers=["y"])
    assert code == 3
    assert "config.toml" in err


def test_arm_refuses_an_unusable_state_directory(world):
    world.deploy()
    world.state_dir.rmdir()
    assert world.run("arm", answers=["y"])[0] == 1


def test_arming_again_restarts_the_countdown_after_confirmation(world):
    world.arm()
    world.check(days=10)
    before = world.state
    assert world.run("arm", answers=["n"])[0] == 1
    assert world.state == before
    assert world.run("arm", answers=["y"])[0] == 0
    assert world.state.deadline == world.clock.now + 14 * DAY
    assert world.state.alerts_sent == ()


def test_arming_after_a_delivery_needs_no_confirmation(world):
    world.arm()
    world.until_deadline()
    world.check()
    assert world.run("arm")[0] == 0
    assert world.questions == []
    assert world.state.deliveries == ()


def test_arming_replaces_a_damaged_state_after_confirmation(world):
    world.arm()
    (world.state_dir / "state.json").write_text("{")
    assert world.run("arm", answers=["n"])[0] == 1
    assert world.run("arm", answers=["y"])[0] == 0
    assert world.state.status == "armed"


def test_arming_ends_a_clock_error_after_showing_both_times(world):
    world.arm()
    world.run("disarm")
    world.check(days=30)
    world.clock.advance(days=-30)
    assert world.run("arm", answers=["n"])[0] == 4
    assert "2027-01-31T13:00:00+01:00" in world.questions[0]
    assert "2027-01-01T13:00:00+01:00" in world.questions[0]
    assert world.run("arm", answers=["y"])[0] == 0
    assert world.check(minutes=5) == 0


def test_arm_warns_about_a_late_first_alert(world):
    world.deploy(timing__alerts=["1h"])
    code, out, err = world.run("arm", answers=["y"])
    assert code == 0
    assert "2027-01-16T12:00:00+01:00" in out + err
    assert "2027-01-15T13:00:00+01:00" in out + err


def test_arm_warns_if_no_junk_folder_is_read(world):
    world.deploy()
    world.mailbox.other_folders = ("Spam", "Archives")
    code, _, err = world.run("arm", answers=["y"])
    assert code == 0
    assert "junk folder" in err
    assert "service_account.folders" in err
    assert err.splitlines()[-2:] == ["- Spam", "- Archives"]


def test_arm_does_not_list_folders_that_do_not_exist(world):
    world.deploy()
    _, _, err = world.run("arm", answers=["y"])
    assert "junk folder" in err
    assert "Other folders" not in err


def test_arm_does_not_warn_if_another_folder_is_read(world):
    world.deploy()
    world.mailbox.read_folders = ("INBOX", "Spam")
    world.mailbox.other_folders = ("Archives",)
    assert world.run("arm", answers=["y"])[2] == ""


def test_arm_continues_if_the_copy_cannot_be_saved(world):
    world.kube_error = "the Kubernetes API answered 403"
    world.deploy()
    code, _, err = world.run("arm", answers=["y"])
    assert code == 0
    assert "403" in err


def test_arming_a_changed_configuration_makes_it_active(world):
    world.arm()
    world.deploy(timing__countdown="30d")
    assert world.run("arm", answers=["y"])[0] == 0
    assert world.state.deadline == START + 30 * DAY
    world.check(minutes=5)
    assert world.state.deadline == START + 30 * DAY
    assert world.titles() == ["[simple-dms] New configuration in use"]


def test_arm_waits_for_the_lock(world, monkeypatch):
    from simple_dms import state

    world.deploy()
    monkeypatch.setattr(state, "LOCK_TIMEOUT", 0.0)
    with state.lock(world.state_dir):
        assert world.run("arm", answers=["y"])[0] == 5


def test_the_language_of_the_command(world):
    world.environment["LANG"] = "fr_FR.UTF-8"
    assert world.run("arm")[0] == 3  # no configuration: uses the system language, without failing


# --- check and run --------------------------------------------------------------------------------


def test_check(world):
    world.deploy()
    code, out, err = world.run("check")
    assert code == 4
    assert "check_started" in out
    assert "state_error" in err
    world.arm()
    assert world.run("check")[0] == 0


def test_run_stops_on_a_signal(world, monkeypatch):
    world.arm()
    handlers = {}
    monkeypatch.setattr(signal, "signal", handlers.__setitem__)
    checks = []

    def stop_during_the_second_wait(event, timeout=None):
        checks.append(timeout)
        if len(checks) == 2:
            handlers[signal.SIGTERM](signal.SIGTERM, None)
        return event.is_set()

    monkeypatch.setattr(threading.Event, "wait", stop_during_the_second_wait)
    code, out, _ = world.run("run")
    assert code == 0
    assert checks == [300.0, 300.0]
    assert out.count("check_finished") == 2
    assert set(handlers) == {signal.SIGTERM, signal.SIGINT}


def test_a_signal_during_a_delivery_finishes_the_current_send(world, monkeypatch):
    world.arm()
    world.until_deadline()
    world.mail.sent.clear()
    handlers = {}
    monkeypatch.setattr(signal, "signal", handlers.__setitem__)
    world.mail.on_send = lambda to: handlers[signal.SIGTERM](signal.SIGTERM, None)
    assert world.run("run")[0] == 0
    assert world.finals() == ["sam@example.org"]
    assert [d.status for d in world.state.deliveries] == ["sent", "pending"]


def test_seal_without_a_configuration(world, message):
    (world.config_dir / "config.toml").unlink()
    code, _, err = seal(world, message)
    assert code == 3
    assert "init" in err
