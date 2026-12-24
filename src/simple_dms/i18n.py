"""Language selection, translated texts, durations and times."""

import gettext
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

LANGUAGES = (
    "en", "fr", "es", "de", "it", "pt", "nl", "pl", "cs", "ro", "sv", "da", "el", "uk", "tr",
    "zh_CN", "ja", "ko",
)  # fmt: skip
DOMAIN = "simple_dms"
LOCALES = Path(__file__).parent / "locales"

_sent: list[tuple[str, ...]] = []


def N_(text: str) -> str:
    """Mark a text displayed by commands for translation."""
    return text


def sent(text: str) -> str:
    """Mark a text used in emails: it is translated and must never contain a secret."""
    _sent.append((text,))
    return text


def sent_plural(one: str, many: str) -> tuple[str, str]:
    _sent.append((one, many))
    return one, many


@dataclass(frozen=True)
class Message:
    """A text to translate later, with its values."""

    text: str
    values: Mapping[str, object] = field(default_factory=dict)


DAYS = sent_plural("{count} day", "{count} days")
HOURS = sent_plural("{count} hour", "{count} hours")
MINUTES = sent_plural("{count} minute", "{count} minutes")
LESS_THAN_A_MINUTE = sent("less than a minute")


class Translator:
    def __init__(self, language: str):
        self.language = language
        self._catalog = gettext.translation(DOMAIN, LOCALES, [language], fallback=True)

    def __call__(self, text: str, /, **values: object) -> str:
        return self._catalog.gettext(text).format(**values)

    def known(self, text: str) -> str:
        """Translate a stored text, or show it unchanged if it is not one of the tool's."""
        return self._catalog.gettext(text)

    def message(self, message: Message) -> str:
        return self(message.text, **message.values)

    def plural(self, forms: tuple[str, str], count: int) -> str:
        return self._catalog.ngettext(*forms, count).format(count=count)

    def duration(self, duration: timedelta) -> str:
        """Rounded down, in the largest unit that gives at least 2."""
        minutes = int(duration.total_seconds() // 60)
        if minutes >= 2 * 24 * 60:
            return self.plural(DAYS, minutes // (24 * 60))
        if minutes >= 2 * 60:
            return self.plural(HOURS, minutes // 60)
        if minutes >= 1:
            return self.plural(MINUTES, minutes)
        return self(LESS_THAN_A_MINUTE)

    def forms(self, texts: tuple[str, ...]) -> Iterator[str]:
        """Every form of a text in this language."""
        if len(texts) == 1:
            yield self._catalog.gettext(texts[0])
        else:
            for count in (*range(201), 1000, 1_000_000):
                yield self._catalog.ngettext(*texts, count)


def translator(language: str) -> Translator:
    return Translator(language)


def sent_texts() -> set[str]:
    """Every text used in emails, in every language."""
    return {
        form
        for language in LANGUAGES
        for t in [translator(language)]
        for texts in _sent
        for form in t.forms(texts)
    }


def system_language(environment: Mapping[str, str] = os.environ) -> str:
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        if value := environment.get(name):
            locale = value.split(".")[0].split("@")[0]
            for candidate in (locale, locale.split("_")[0]):
                if candidate in LANGUAGES:
                    return candidate
            break
    return "en"


def format_time(time: datetime, timezone: str) -> str:
    return time.astimezone(ZoneInfo(timezone)).isoformat(timespec="seconds")
