from datetime import timedelta

import pytest

from helpers import START
from simple_dms import i18n


def test_18_languages():
    assert len(i18n.LANGUAGES) == len(set(i18n.LANGUAGES)) == 18


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({}, "en"),
        ({"LANG": "fr_FR.UTF-8"}, "fr"),
        ({"LANG": "fr_FR.UTF-8", "LC_MESSAGES": "de_DE"}, "de"),
        ({"LANG": "fr_FR.UTF-8", "LC_ALL": "it"}, "it"),
        ({"LANG": "fr_FR.UTF-8", "LC_ALL": ""}, "fr"),
        ({"LANG": "zh_CN.UTF-8"}, "zh_CN"),
        ({"LANG": "zh_TW.UTF-8"}, "en"),
        ({"LANG": "pt_BR@x"}, "pt"),
        ({"LANG": "C"}, "en"),
        ({"LANG": "ru_RU"}, "en"),
    ],
)
def test_system_language(environment, expected):
    assert i18n.system_language(environment) == expected


def test_missing_translations_use_english():
    t = i18n.translator("fr")
    assert t("A text that nobody translated: {value}", value=3) == (
        "A text that nobody translated: 3"
    )


def test_an_unknown_language_uses_english():
    assert i18n.translator("xx")("Hello") == "Hello"


def test_a_message_carries_its_values():
    message = i18n.Message("The limit is {limit}", {"limit": 5})
    assert i18n.translator("en").message(message) == "The limit is 5"


def test_values_are_never_interpreted():
    assert i18n.translator("en")("{name}", name="{secret}") == "{secret}"


@pytest.mark.parametrize(
    ("duration", "expected"),
    [
        (timedelta(days=3, hours=5), "3 days"),
        (timedelta(days=1, hours=23), "47 hours"),
        (timedelta(days=2), "2 days"),
        (timedelta(hours=1, minutes=59), "119 minutes"),
        (timedelta(minutes=1), "1 minute"),
        (timedelta(seconds=59), "less than a minute"),
        (timedelta(seconds=-5), "less than a minute"),
    ],
)
def test_durations(duration, expected):
    assert i18n.translator("en").duration(duration) == expected


def test_times_show_their_offset():
    assert i18n.format_time(START, "Europe/Paris") == "2027-01-01T13:00:00+01:00"
    assert i18n.format_time(START, "UTC") == "2027-01-01T12:00:00+00:00"
