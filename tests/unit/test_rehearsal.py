"""Recipient rehearsal: spec.md FR-031 to FR-036."""

import io
import json
import re
from io import BytesIO

import pytest
from pypdf import PdfReader

from fakes import FakeTransport
from helpers import SECRET_1, SECRET_2, SECRET_3, START, toml
from simple_dms import config as c
from simple_dms import rehearsal, sealed
from simple_dms.events import EventLog

CODE = "012345"
SAM, KIM = "sam@example.org", "kim@example.org"


class Setup:
    def __init__(self, fonts=(), **changes):
        self.config = c.parse(toml(**changes))
        self.mail = FakeTransport()(self.config.account)
        self.log = io.StringIO()
        self.events = EventLog(lambda: START, None, self.log, self.log)
        self.fonts = fonts

    def send(self, code=CODE):
        return list(
            rehearsal.send(
                self.config,
                self.config.recipients,
                SECRET_2,
                code,
                self.mail,
                self.events,
                self.fonts,
            )
        )

    def logged(self):
        return [json.loads(line) for line in self.log.getvalue().splitlines()]

    def pdf(self, index=0):
        [attached] = self.mail.sent[index][1].iter_attachments()
        return attached.get_content()

    def text(self, index=0):
        return PdfReader(BytesIO(self.pdf(index)), password=SECRET_2).pages[0].extract_text()


def test_the_code_has_six_digits(monkeypatch):
    assert all(re.fullmatch("[0-9]{6}", rehearsal.new_code()) for _ in range(200))
    monkeypatch.setattr(rehearsal.secrets, "randbelow", lambda limit: 42)
    assert rehearsal.new_code() == "000042"


def test_each_run_has_a_new_code():
    assert len({rehearsal.new_code() for _ in range(20)}) > 15


def test_every_recipient_gets_the_same_code():
    setup = Setup()
    assert setup.send() == [(SAM, None), (KIM, None)]
    assert [to for to, _ in setup.mail.sent] == [SAM, KIM]
    for index in (0, 1):
        assert CODE in setup.text(index)
        assert "test" in setup.text(index)


def test_the_pdf_is_encrypted_like_the_final_message():
    setup = Setup()
    setup.send()
    tested = PdfReader(BytesIO(setup.pdf()))
    final = PdfReader(BytesIO(sealed.create_pdf("Hello", SECRET_2)))
    assert tested.is_encrypted
    for key in ("/V", "/R", "/Length", "/CF"):
        first, second = (r.trailer["/Encrypt"].get(key) for r in (tested, final))
        assert first == second
    assert not tested.decrypt("another passphrase")


def test_the_code_and_the_secrets_appear_nowhere_else():
    setup = Setup()
    setup.mail.errors[KIM] = f"550 {SECRET_2}"
    results = setup.send()
    message = setup.mail.sent[0][1]
    visible = [message["Subject"], message.get_body().get_content(), setup.log.getvalue()]
    visible.append(str(results))
    for text in visible:
        for hidden in (CODE, SECRET_1, SECRET_2, SECRET_3):
            assert hidden not in text
    assert CODE.encode() not in setup.pdf()


def test_a_failure_for_one_recipient_does_not_stop_the_others():
    setup = Setup()
    setup.mail.errors[SAM] = "550 no such user"
    assert setup.send() == [(SAM, "550 no such user"), (KIM, None)]
    assert [(e["event"], e["recipient"]) for e in setup.logged()] == [
        ("send_failed", SAM),
        ("rehearsal_sent", KIM),
    ]


def test_a_refused_login_is_not_repeated():
    """Providers may block an account after repeated refusals."""
    setup = Setup()
    setup.mail.refused_passwords.add(SECRET_3)
    assert setup.send() == [(SAM, "refused"), (KIM, "refused")]
    assert setup.mail.logins == 1


def test_a_text_that_the_pdf_cannot_display_is_in_english(monkeypatch):
    """For example Japanese, without a Japanese font."""
    setup = Setup(recipients=[{"address": SAM, "language": "ja"}])
    english = rehearsal.translator("en")

    class Japanese:
        def __call__(self, text, **values):
            return "これは試験です {code}".format(**values)

    monkeypatch.setattr(
        rehearsal, "translator", lambda language: Japanese() if language == "ja" else english
    )
    setup.send()
    assert "This is a test" in setup.text()
    assert CODE in setup.text()


def test_the_text_uses_the_language_of_the_recipient(monkeypatch):
    setup = Setup(recipients=[{"address": SAM, "language": "fr"}])
    monkeypatch.setattr(
        rehearsal, "translator", lambda language: lambda text, **v: f"{language} été {v['code']}"
    )
    setup.send()
    assert f"fr été {CODE}" in setup.text()


def test_an_unusual_name_does_not_prevent_the_test():
    """The PDF could not display it."""
    setup = Setup(monitored_person__name="أليكس 😀")
    assert setup.send() == [(SAM, None), (KIM, None)]
    assert "😀" in setup.mail.sent[0][1].get_body().get_content()


@pytest.mark.parametrize("number", [0, 1])
def test_extra_fonts_are_used(tmp_path, number):
    path = tmp_path / "extra.ttf"
    path.write_bytes(sealed.FONT.read_bytes())
    setup = Setup(fonts=[path])
    setup.send()
    assert CODE in setup.text(number)
