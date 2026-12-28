"""Rules of contracts/configuration.md."""

import re
from datetime import timedelta
from pathlib import Path

import pytest

from helpers import SECRET_1, SECRET_2, SECRET_3, toml
from simple_dms import config as c
from simple_dms.i18n import translator

CONTRACT = Path(__file__).parents[2] / "specs/001-email-dead-man-switch/contracts/configuration.md"


def problems(texts=(), **changes):
    with pytest.raises(c.ConfigError) as error:
        c.parse(toml(**changes), texts)
    return {p.setting: translator("en").message(p) for p in error.value.problems}


def test_the_documented_example_is_valid():
    example = re.search(r"```toml\n(.*?)```", CONTRACT.read_text(), re.S)[1]
    config = c.parse(example.encode())
    assert config.person.name == "Alex"
    assert config.recipients[0].note == "Die Passphrase liegt im blauen Umschlag."
    assert config.final_subject == "A message from Alex"
    assert config.timing == c.Timing()


def test_defaults():
    config = c.parse(
        toml(
            monitored_person__language=None,
            monitored_person__timezone=None,
            service_account__folders=None,
        )
    )
    timing = config.timing
    assert timing.countdown == timedelta(days=14)
    assert timing.alerts == tuple(timedelta(days=d) for d in (5, 4, 3, 2, 1))
    assert timing.minimum_notice == timedelta(hours=24)
    assert timing.check_interval == timedelta(minutes=5)
    assert timing.retry_interval == timedelta(minutes=5)
    assert timing.max_retry_interval == timedelta(hours=6)
    assert timing.mailbox_warning_interval == timedelta(hours=24)
    assert timing.mailbox_search_period == timedelta(days=2)
    assert config.max_email_size == 5 * 1024 * 1024
    assert config.proof_subject == "simple-dms OK"
    assert config.status_subject == "simple-dms status"
    assert config.status_reply_interval == timedelta(minutes=5)
    assert config.final_subject is None
    assert config.extra_fonts == ()
    assert config.person.language == "en"
    assert config.person.timezone == "UTC"
    assert config.account.folders == ("INBOX",)
    assert config.recipients[0].note is None


def test_no_recipients_is_accepted():
    assert c.parse(toml(recipients=None)).recipients == ()


@pytest.mark.parametrize(
    ("text", "expected"),
    [("90s", timedelta(seconds=90)), ("2h", timedelta(hours=2)), ("3d", timedelta(days=3))],
)
def test_durations(text, expected):
    assert c.parse(toml(timing__mailbox_search_period=text)).timing.mailbox_search_period == (
        expected
    )


@pytest.mark.parametrize("text", ["90s", "5m", "36h", "14d", "5s"])
def test_durations_are_shown_as_they_are_written(text):
    assert c.format_duration(c.parse_duration(text)) == text


@pytest.mark.parametrize("text", ["0d", "-1d", "1.5d", "1w", "d", "", "10", "٣d", "99999999d"])
def test_invalid_durations(text):
    assert "timing.countdown" in problems(timing__countdown=text)


@pytest.mark.parametrize(
    ("changes", "setting"),
    [
        ({"timing__alerts": []}, "timing.alerts"),
        ({"timing__alerts": ["1d", "24h"]}, "timing.alerts"),
        ({"timing__alerts": ["14d"]}, "timing.alerts"),
        ({"timing__alerts": ["1x"]}, "timing.alerts"),
        ({"timing__alerts": [1]}, "timing.alerts"),
        ({"timing__alerts": "1d"}, "timing.alerts"),
        ({"timing__minimum_notice": "14d"}, "timing.minimum_notice"),
        ({"timing__check_interval": "14d"}, "timing.check_interval"),
        ({"timing__retry_interval": "14d"}, "timing.retry_interval"),
        ({"timing__max_retry_interval": "14d"}, "timing.max_retry_interval"),
        ({"timing__max_retry_interval": "1m"}, "timing.max_retry_interval"),
        ({"timing__countdown": 14}, "timing.countdown"),
        ({"mailbox__max_email_size": "99KiB"}, "mailbox.max_email_size"),
        ({"mailbox__max_email_size": "21MiB"}, "mailbox.max_email_size"),
        ({"mailbox__max_email_size": "5MB"}, "mailbox.max_email_size"),
        ({"monitored_person__timezone": "Mars/Base"}, "monitored_person.timezone"),
        ({"monitored_person__timezone": "../etc/passwd"}, "monitored_person.timezone"),
        ({"monitored_person__language": "ru"}, "monitored_person.language"),
        ({"monitored_person__name": ""}, "monitored_person.name"),
        ({"monitored_person__name": None}, "monitored_person.name"),
        ({"monitored_person__address": "alex"}, "monitored_person.address"),
        ({"monitored_person__address": "Alex <a@b.org>"}, "monitored_person.address"),
        ({"monitored_person__address": "élan@example.org"}, "monitored_person.address"),
        ({"service_account__imap_port": 0}, "service_account.imap_port"),
        ({"service_account__smtp_port": 70000}, "service_account.smtp_port"),
        ({"service_account__smtp_port": True}, "service_account.smtp_port"),
        ({"service_account__smtp_security": "none"}, "service_account.smtp_security"),
        ({"service_account__password": "motdepassé"}, "service_account.password"),
        ({"service_account__username": "élan"}, "service_account.username"),
        ({"service_account__folders": []}, "service_account.folders"),
        ({"service_account__folders": [""]}, "service_account.folders"),
        ({"service_account": None}, "service_account"),
        ({"service_account": "x"}, "service_account"),
        ({"recipients": "x"}, "recipients"),
        ({"recipients": ["x"]}, "recipients"),
        ({"monitored_person": "x"}, "monitored_person"),
        ({"timing": "x"}, "timing"),
        ({"mailbox": "x"}, "mailbox"),
        ({"final": "x"}, "final"),
        ({"proof_of_life": "x"}, "proof_of_life"),
        ({"status_request": "x"}, "status_request"),
        ({"monitored_person__timezone": ""}, "monitored_person.timezone"),
        ({"final__subject": ""}, "final.subject"),
        ({"final__subject": "x" * 151}, "final.subject"),
        ({"final__extra_fonts": [1]}, "final.extra_fonts"),
        ({"proof_of_life__subject": "??"}, "proof_of_life.subject"),
        ({"status_request__subject": ""}, "status_request.subject"),
        ({"status_request__subject": "?!"}, "status_request.subject"),
        ({"status_request__subject": "ok SIMPLE-DMS status"}, "status_request.subject"),
        ({"monitored_person__surprise": "x"}, "monitored_person.surprise"),
        ({"surprise": "x"}, "surprise"),
        ({"monitored_person__passphrase": "x"}, "monitored_person.passphrase"),
        ({"passphrase": "x"}, "passphrase"),
    ],
)
def test_invalid_settings_are_named(changes, setting):
    found = problems(**changes)
    assert list(found) == [setting]
    assert found[setting]


def test_the_supported_languages_are_listed():
    message = problems(monitored_person__language="ru")["monitored_person.language"]
    assert "zh_CN" in message
    assert "fr" in message


def test_a_passphrase_setting_is_explained():
    assert "never" in problems(passphrase=SECRET_2)["passphrase"]


@pytest.mark.parametrize(
    ("recipient", "setting"),
    [
        ({"address": "SAM@example.org"}, "recipients[2].address"),
        ({"address": "alex@example.org"}, None),
        ({"address": "Switch@example.org"}, "recipients[2].address"),
        ({"address": "x"}, "recipients[2].address"),
        ({"address": "x@example.org", "note": ""}, "recipients[2].note"),
        ({"address": "x@example.org", "note": "n" * 1001}, "recipients[2].note"),
        ({"address": "x@example.org", "note": "a\x1b[2J"}, "recipients[2].note"),
        ({"address": "x@example.org", "language": "xx"}, "recipients[2].language"),
        ({"address": "x@example.org", "other": "xx"}, "recipients[2].other"),
        ({"address": "x@example.org", "note": "Think of BLUE  HORSE"}, "recipients[2].note"),
        ({"address": "x@example.org", "note": SECRET_3}, "recipients[2].note"),
    ],
)
def test_recipients(recipient, setting):
    recipients = [{"address": "sam@example.org"}, recipient]
    if setting is None:
        assert len(c.parse(toml(recipients=recipients)).recipients) == 2
    else:
        assert setting in problems(recipients=recipients)


def test_a_note_can_have_several_lines():
    recipients = [{"address": "sam@example.org", "note": "one\r\ntwo"}]
    assert c.parse(toml(recipients=recipients)).recipients[0].note == "one\ntwo"


def test_the_service_account_differs_from_the_monitored_person():
    assert "service_account.address" in problems(service_account__address="ALEX@example.org")


@pytest.mark.parametrize("character", ["\n", "\r", "\0", "\x1b", "\x7f", "\u2028"])
@pytest.mark.parametrize(
    "setting",
    ["monitored_person__name", "final__subject", "service_account__password"],
)
def test_control_characters_are_refused(setting, character):
    assert setting.replace("__", ".") in problems(**{setting: f"Alex{character}Bcc: x"})


@pytest.mark.parametrize("folder", ['IN"BOX\r\nA1 DELETE', "a\x00"])
def test_control_characters_are_refused_in_folders(folder):
    assert "service_account.folders" in problems(service_account__folders=[folder])


@pytest.mark.parametrize("secret", ["123456", "20270101", "abc12345", "a b c d", "blue"])
def test_a_weak_secret_1_is_refused(secret):
    assert "monitored_person.secret" in problems(monitored_person__secret=secret)


def test_errors_never_show_secrets():
    found = str(problems(monitored_person__secret="1234567890", service_account__password="a\nb"))
    assert "1234567890" not in found


@pytest.mark.parametrize(
    ("changes", "setting"),
    [
        ({"monitored_person__secret": "Remaining Time"}, "monitored_person.secret"),
        ({"service_account__password": "time"}, "service_account.password"),
    ],
)
def test_secrets_present_in_the_tools_texts_are_refused(changes, setting):
    assert list(problems(["The remaining time is short"], **changes)) == [setting]


@pytest.mark.parametrize(
    ("changes", "setting"),
    [
        ({"monitored_person__name": "Blue Horse"}, "monitored_person.name"),
        ({"final__subject": "the bluehorse"}, "final.subject"),
        ({"monitored_person__address": "bluehorse@example.org"}, "monitored_person.address"),
        ({"proof_of_life__subject": "blue horse"}, "proof_of_life.subject"),
        ({"status_request__subject": SECRET_3}, "status_request.subject"),
    ],
)
def test_secrets_present_in_user_texts_are_refused(changes, setting):
    assert setting in problems(**changes)


@pytest.mark.parametrize("content", [b"\xff", b"a = ", b"a = 1\na = 2"])
def test_an_unreadable_file_is_a_configuration_error(content):
    with pytest.raises(c.ConfigError) as error:
        c.parse(content)
    assert error.value.problems[0].setting == "config.toml"


def test_all_problems_are_reported_together():
    assert len(problems(timing__countdown="0d", monitored_person__language="xx")) == 2


def test_the_transmitted_forms_of_the_password():
    account = c.parse(toml(service_account__password='a"b\\c-1234')).account
    assert account.transmitted_passwords == (
        'a"b\\c-1234',
        'a\\"b\\\\c-1234',  # IMAP
        "YSJiXGMtMTIzNA==",  # SMTP, LOGIN
        "AHN3aXRjaEBleGFtcGxlLm9yZwBhImJcYy0xMjM0",  # SMTP, PLAIN
    )


def test_secrets_are_not_in_the_representation():
    text = repr(c.parse(toml()))
    assert SECRET_1 not in text
    assert SECRET_3 not in text


@pytest.mark.parametrize(
    ("mode", "refused"), [(0o600, False), (0o440, False), (0o604, True), (0o602, True)]
)
def test_file_permissions(tmp_path, mode, refused):
    path = tmp_path / "config.toml"
    path.write_text("x")
    path.chmod(mode)
    assert c.exposed_files([path, tmp_path / "missing"]) == ([path] if refused else [])


# --- SECRET_2 ---------------------------------------------------------------------------------


def passphrase_problems(passphrase, texts=(), **changes):
    config = c.parse(toml(**changes))
    return [translator("en").message(p) for p in c.passphrase_problems(passphrase, config, texts)]


def test_the_documented_passphrase_is_accepted():
    assert passphrase_problems(SECRET_2) == []


@pytest.mark.parametrize(
    ("passphrase", "count", "word"),
    [
        ("Ab1 Cd2 Ef3 Gh4", 1, "16"),
        ("Ab1 Cd2 Ef3 Gh4 " * 8, 1, "127"),
        ("Seven green boats crossé 4", 1, "accent"),
        ("Aa1 Aa1 Aa1 Aa1 Aa1", 1, "8"),
        ("seven green boats cross", 1, "three"),
        ("My friend ALEX has 4 boats", 1, "name"),
        ("Write to SAM@example.org 4", 1, "address"),
        ("aaaa", 3, ""),
    ],
)
def test_each_complexity_rule(passphrase, count, word):
    found = passphrase_problems(passphrase)
    assert len(found) == count
    assert word in found[0]
    assert not any(passphrase in message for message in found)


@pytest.mark.parametrize(
    "passphrase",
    ["My Blue  HORSE runs 4 miles", "My app-password-xyz IS 4 you"],
)
def test_a_passphrase_containing_another_secret_is_refused(passphrase):
    assert len(passphrase_problems(passphrase)) == 1


def test_a_passphrase_contained_in_another_secret_is_refused():
    assert passphrase_problems(SECRET_2, monitored_person__secret=f"x {SECRET_2} y")


def test_a_passphrase_present_in_sent_text_is_refused():
    assert passphrase_problems(SECRET_2, texts=[f"Say {SECRET_2.upper()}!"])
    note = [{"address": "sam@example.org", "note": SECRET_2}]
    assert "recipients[1].note" in passphrase_problems(SECRET_2, recipients=note)[0]


# --- Words ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Re:[simple-dms] OK? 3 days", {"re", "simple-dms", "ok", "3", "days"}),
        ("token", {"token"}),
        ("", set()),
    ],
)
def test_words(title, expected):
    assert c.words(title) == expected
