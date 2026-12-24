"""Translations: spec.md FR-024 to FR-026, research.md R6."""

import io
import re
from functools import cache
from io import BytesIO
from pathlib import Path

import pytest
from babel.messages.extract import extract_from_dir
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po
from pypdf import PdfReader

from fakes import PDF
from helpers import SECRET_1, SECRET_2, SECRET_3
from simple_dms import i18n, rehearsal, sealed
from simple_dms import state as states

LOCALES = i18n.LOCALES
SOURCE = LOCALES.parent
TRANSLATED = [language for language in i18n.LANGUAGES if language != "en"]
KEYWORDS = {"N_": None, "E_": None, "sent": None, "sent_plural": (1, 2)}
ALEX, SAM, KIM = "alex@example.org", "sam@example.org", "kim@example.org"
# Commands, files, settings and quoted values that must not be translated.
TECHNICAL = re.compile(
    r"simple-dms(?: arm\b)?|\b\w+\.(?:toml|pdf|check|extra_fonts|subject)\b|retry_interval"
    r'|"[^"]+"|: (?:seal|init)\b|\bdry-run\b|UTF-8|\bKubernetes\b|\[[A-Z]+\]$'
)


@cache
def template():
    with (LOCALES / "simple_dms.pot").open("rb") as file:
        return read_po(file)


def catalog(language):
    with (LOCALES / language / "LC_MESSAGES" / "simple_dms.po").open("rb") as file:
        return read_po(file, locale=language)


def ids(messages):
    return {message.id for message in messages if message.id}


def forms(value):
    return (value,) if isinstance(value, str) else tuple(value)


# --- Catalogs -----------------------------------------------------------------------------------


def test_the_template_contains_every_text():
    found = {
        text if isinstance(text, str) else tuple(text)
        for _, _, text, _, _ in extract_from_dir(SOURCE, keywords=KEYWORDS)
    }
    assert ids(template()) == found


def test_only_the_supported_languages():
    assert sorted(path.name for path in LOCALES.iterdir() if path.is_dir()) == sorted(TRANSLATED)


@pytest.mark.parametrize("language", TRANSLATED)
def test_the_catalog_is_complete(language):
    messages = catalog(language)
    assert ids(messages) == ids(template())
    for message in messages:
        if message.id:
            assert not message.fuzzy, message.id
            assert all(forms(message.string)), message.id
            expected = 1 if isinstance(message.id, str) else messages.num_plurals
            assert len(forms(message.string)) == expected, message.id


@pytest.mark.parametrize("language", TRANSLATED)
def test_the_translations_have_the_same_structure(language):
    def placeholders(text):
        return sorted(set(re.findall(r"{\w*}", text)))

    for message in catalog(language):
        if not message.id:
            continue
        source = forms(message.id)[-1]
        for text in forms(message.string):
            assert placeholders(text) == placeholders(source), text
            assert text.count("{") == text.count("}") == len(re.findall(r"{\w+}", text)), text
            assert text.count("\n\n") == source.count("\n\n"), text
            assert text == text.lstrip()
            assert text[len(text.rstrip()) :] == source[len(source.rstrip()) :], text
            assert re.findall(r"(?m)^\d\.", text) == re.findall(r"(?m)^\d\.", source), text
            for word in TECHNICAL.findall(source):
                if not word.startswith("["):
                    assert word in text, (word, text)


@pytest.mark.parametrize("language", TRANSLATED)
def test_the_compiled_catalog_is_up_to_date(language):
    compiled = io.BytesIO()
    write_mo(compiled, catalog(language))
    path = LOCALES / language / "LC_MESSAGES" / "simple_dms.mo"
    assert path.read_bytes() == compiled.getvalue()


# --- Emails and commands ------------------------------------------------------------------------


def english_left(text, language):
    """English texts of the tool that are still in `text`."""
    t = i18n.translator(language)
    flat = " ".join(text.split())
    left = []
    for message in template():
        for source in forms(message.id) if message.id else ():
            translated = " ".join(t.known(source).split())
            for part in re.split(r"{\w+}|\n", source):
                part = " ".join(part.split())
                if len(part) >= 10 and part in flat and part not in translated:
                    left.append(part)
    return left


def test_english_is_detected():
    assert english_left("x The switch is armed. x", "fr") == ["The switch is armed."]
    assert english_left(i18n.translator("fr")("The switch is armed."), "fr") == []


def changes(language, **others):
    return {
        "monitored_person__language": language,
        "recipients": [
            {"address": SAM, "language": language, "note": "Ask {Kim} é 日本."},
            {"address": KIM, "language": language},
        ],
        **others,
    }


@pytest.mark.parametrize("language", TRANSLATED)
def test_every_command_and_email(world, language):
    """A complete life of the switch, with its errors."""
    world.environment["LANG"] = language
    outputs = []

    def run(*arguments, code=0, **options):
        result, out, err = world.run(*arguments, **options)
        assert result == code, (arguments, err)
        shown = "\n".join(line for line in err.splitlines() if not line.startswith("{"))
        outputs.extend([out, shown, *world.questions])
        return out

    message = world.config_dir.parent / "message.txt"
    message.write_text("Ça va ?")
    run("init")
    run("init", code=1)
    run("status", code=4)
    world.deploy(**changes(language))
    run("seal", str(message), secrets=["short"] * 2, code=1)
    run("seal", str(message), secrets=[SECRET_2] * 2, answers=["y"])
    world.deploy(**changes(language))
    run("rehearse", secrets=["another passphrase 1 A"], code=3)
    run("rehearse", secrets=[SECRET_2], answers=["y"])
    run("dry-run", "--send")
    world.kube_error = "the tool is not running in a cluster"
    run("arm", answers=["n"], code=1)
    run("arm", answers=["y"])
    world.check()
    world.kube_error = None
    world.check(minutes=30)
    run("arm", answers=["y"])
    run("status")
    run("dry-run", "--send")

    world.mailbox.receive()
    world.check(minutes=5)
    world.mailbox.receive("status")
    world.check(minutes=5)
    world.deploy(**changes(language, timing__countdown="0d", timing__alerts=["x"]))
    world.check(minutes=5)
    run("status")
    run("arm", code=3)
    world.deploy(**changes(language, recipients=None))
    world.check(minutes=5)
    world.deploy(**changes(language, timing__countdown="13d"))
    world.check(minutes=5)

    world.mailbox.error = "timed out"
    world.check(minutes=5)
    run("status")
    world.mailbox.error = None
    world.until_deadline()
    world.mail.errors = {KIM: "451 later"}
    world.check()
    run("status")
    run("dry-run")
    world.mail.errors = {}
    world.mailbox.receive()
    world.check(minutes=5)
    run("status")
    run("disarm")

    run("arm", answers=["y"])
    world.until_deadline()
    world.check(hours=1)
    assert world.state.status == "delivered"
    run("status")

    run("arm", answers=["y"])
    world.mail.refused_passwords.add("other-password")
    world.deploy(**changes(language, service_account__password="other-password"))
    world.check(minutes=5)
    assert world.state.status == "failed"
    run("status")
    (world.state_dir / "state.json").write_text("{")
    run("status", code=4)

    texts = [f"{m['Subject']}\n{m.get_body().get_content()}" for _, m in world.mail.sent]
    assert len(texts) > 30
    for text in [*outputs, *texts]:
        assert english_left(text, language) == []
        assert SECRET_1 not in text
        assert SECRET_3 not in text


@pytest.mark.parametrize("language", TRANSLATED)
@pytest.mark.parametrize("command", [[], ["seal"], ["rehearse"], ["dry-run"], ["status"]])
def test_the_help(world, capsys, language, command):
    world.environment["LC_ALL"] = language
    with pytest.raises(SystemExit) as stopped:
        world.run(*command, "--help")
    assert stopped.value.code == 0
    out = capsys.readouterr().out
    assert "simple-dms" in out
    assert english_left(out, language) == []


def test_each_person_reads_their_own_language(world):
    recipients = [{"address": SAM, "language": "de"}, {"address": KIM, "language": "ja"}]
    world.arm(monitored_person__language="fr", recipients=recipients)
    world.until_deadline()
    world.check()
    bodies = {to: message.get_body().get_content() for to, message in world.mail.sent}
    assert "Bonjour" in bodies[ALEX]
    assert "Guten Tag" in bodies[SAM]
    assert "こんにちは" in bodies[KIM]


# --- Texts of the user --------------------------------------------------------------------------


def test_the_texts_of_the_user_are_never_translated(world):
    note = "The switch is armed."
    recipients = [{"address": SAM, "language": "de", "note": note}]
    world.arm(recipients=recipients, final__subject="Status of the switch")
    world.until_deadline()
    world.check()
    message = world.mail.sent[-1][1]
    assert message["Subject"] == "Status of the switch"
    assert note in message.get_body().get_content()
    [attached] = message.iter_attachments()
    assert attached.get_content() == PDF


def test_the_final_message_is_not_translated():
    text = "Deadline: demain, le switch est armé."
    pdf = PdfReader(BytesIO(sealed.create_pdf(text, SECRET_2)), password=SECRET_2)
    assert pdf.pages[0].extract_text() == text


# --- Test PDF -----------------------------------------------------------------------------------


@pytest.mark.parametrize("language", i18n.LANGUAGES)
def test_the_explanation_of_the_test_pdf(language):
    """In English when the bundled font has no characters for the language."""
    text = rehearsal._explanation(language, "123456", ())
    english = i18n.translator("en")(rehearsal.EXPLANATION, code="123456")
    assert (text == english) == (language in ("en", "zh_CN", "ja", "ko"))
    assert "123456" in text
    assert sealed.refused_characters(text, ()) == []


# --- Errors stored in one language and shown in another -------------------------------------------


@pytest.mark.parametrize("language", TRANSLATED)
def test_stored_errors_are_translated(language):
    t = i18n.translator(language)
    cause = "the Kubernetes API answered 403"
    text = t.known(f"the last valid configuration could not be saved: {cause}")
    assert "403" in text
    assert english_left(text, language) == []
    text = t.known('timing.countdown: this setting is required; a.b: choose one of: "x", "y"')
    assert text.startswith("timing.countdown: ")
    assert "a.b: " in text
    assert '"x", "y"' in text
    assert english_left(text, language) == []


def test_errors_with_values_are_known_by_every_process():
    """E_ registers them only when it is executed."""
    for path in SOURCE.glob("*.py"):
        for line in path.read_text().splitlines():
            if "E_(" in line and "def E_" not in line:
                assert re.match(r"[A-Z_]+ = E_\(", line), line


@pytest.mark.parametrize("text", ["", "550 5.1.1: no; such user", "a: b", "{error}", "; "])
def test_other_errors_are_unchanged(text):
    assert i18n.translator("fr").known(text) == text


def test_exceptions_are_translated():
    text = i18n.translator("fr")("The state cannot be used: {error}", error=states.StateError("x"))
    assert text.endswith("x")
    error = states.StateError("the state file is damaged")
    text = i18n.translator("fr")("The state cannot be used: {error}", error=error)
    assert english_left(text, "fr") == []


def test_reviews_are_recorded_for_every_language():
    reviews = Path(LOCALES / "REVIEWS.md").read_text()
    for language in TRANSLATED:
        assert f"| `{language}` |" in reviews
