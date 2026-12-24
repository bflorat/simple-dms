"""rehearse: contracts/cli.md."""

import json
import re
from io import BytesIO

import pytest
from pypdf import PdfReader

from helpers import SECRET_1, SECRET_2, SECRET_3

SAM, KIM = "sam@example.org", "kim@example.org"


@pytest.fixture
def ready(world):
    """The user's computer: three files, and no state directory."""
    world.deploy()
    world.state_dir.rmdir()
    return world


def rehearse(world, *options, answers=("y",), secrets=(SECRET_2,)):
    return world.run("rehearse", *options, answers=answers, secrets=secrets)


def contacted(world):
    return [address for address, _ in world.mail.sent]


def pdf_text(world, index):
    [attached] = world.mail.sent[index][1].iter_attachments()
    reader = PdfReader(BytesIO(attached.get_content()), password=SECRET_2)
    return reader.pages[0].extract_text()


def displayed_code(out):
    [code] = re.findall(r"\b[0-9]{6}\b", out)
    return code


def test_every_recipient_is_tested(ready):
    code, out, err = rehearse(ready)
    assert code == 0
    assert contacted(ready) == [SAM, KIM]
    shown = displayed_code(out)
    assert shown in pdf_text(ready, 0)
    assert shown in pdf_text(ready, 1)
    assert shown not in err
    for address in (SAM, KIM):
        assert re.search(f"{address}: sent", out)
    assert [json.loads(line)["event"] for line in err.splitlines()] == ["rehearsal_sent"] * 2
    assert not ready.state_dir.exists()


def test_the_secret_prompt_then_the_confirmation(ready):
    _, out, err = rehearse(ready)
    secret, confirmation = ready.questions
    assert "Passphrase" in secret
    for address in (SAM, KIM):
        assert address in confirmation
    for text in (out, err, *ready.questions):
        assert SECRET_2 not in text


@pytest.mark.parametrize("address", [KIM, "KIM@Example.org"])
def test_one_recipient(ready, address):
    code, out, _ = rehearse(ready, "--recipient", address)
    assert code == 0
    assert contacted(ready) == [KIM]
    assert SAM not in out + ready.questions[1]


def test_each_run_has_a_new_code(ready, monkeypatch):
    from simple_dms import rehearsal

    codes = iter([1, 2])
    monkeypatch.setattr(rehearsal.secrets, "randbelow", lambda _: next(codes))
    assert [displayed_code(rehearse(ready)[1]) for _ in range(2)] == ["000001", "000002"]


@pytest.mark.parametrize("answers", [(), ("n",), ("",)])
def test_nobody_is_contacted_without_a_confirmation(ready, answers):
    code, out, err = rehearse(ready, answers=answers)
    assert code == 1
    assert "Nothing was sent" in err
    assert ready.mail.logins == 0
    assert not re.search("[0-9]{6}", out)


@pytest.mark.parametrize("secret", ["Another long passphrase 1", "", "é" * 20, "\udce9" * 20])
def test_a_passphrase_that_does_not_match(ready, secret):
    code, _, err = rehearse(ready, secrets=(secret,))
    assert code == 3
    assert "final.pdf" in err
    assert "rehearsal_refused" in err
    assert not secret or secret not in err
    assert ready.mail.logins == 0
    assert len(ready.questions) == 1


def test_a_passphrase_now_present_in_a_note(ready):
    """The note was changed after seal."""
    ready.deploy(recipients=[{"address": SAM, "note": f"Use {SECRET_2}"}])
    code, _, err = rehearse(ready)
    assert code == 3
    assert "recipients[1].note" in err
    assert SECRET_2 not in err
    assert ready.mail.logins == 0


@pytest.mark.parametrize(
    ("prepare", "options", "code", "text"),
    [
        (lambda w: setattr(w, "terminal", False), (), 3, "terminal"),
        (lambda w: w.environment.update(KUBERNETES_SERVICE_HOST="10.0.0.1"), (), 3, "computer"),
        (lambda w: w.deploy(recipients=None), (), 3, "No recipient"),
        (lambda w: None, ("--recipient", "eve@example.org"), 3, "eve@example.org"),
        (lambda w: w.deploy(pdf=None), (), 3, "final.pdf"),
        (lambda w: w.deploy(check=b"{}"), (), 3, "final.check"),
        (lambda w: w.deploy(pdf=b"other", check=b"{}"), (), 3, "final.pdf"),
        (lambda w: w.deploy(timing__countdown="0d"), (), 3, "timing.countdown"),
        (lambda w: w.deploy(final__extra_fonts=["missing.ttf"]), (), 1, "missing.ttf"),
    ],
)
def test_refusals_before_asking_for_the_passphrase(ready, prepare, options, code, text):
    prepare(ready)
    result, _, err = rehearse(ready, *options)
    assert result == code
    assert text in err
    assert ready.questions == []
    assert ready.mail.logins == 0


def test_a_failure_for_one_recipient(ready):
    ready.mail.errors[SAM] = "550 no such user"
    code, out, _ = rehearse(ready)
    assert code == 1
    assert contacted(ready) == [KIM]
    assert re.search(f"{SAM}: not sent .*550 no such user", out)
    assert re.search(f"{KIM}: sent", out)
    assert displayed_code(out)


def test_the_code_is_displayed_before_the_first_email(ready):
    """Otherwise, an interruption would lose a code that recipients already have."""

    def interrupt(to):
        if to == KIM:
            raise KeyboardInterrupt

    ready.mail.on_send = interrupt
    code, out, err = rehearse(ready)
    assert code == 1
    assert displayed_code(out) in pdf_text(ready, 0)
    assert f"{SAM}: sent" in out
    assert "Interrupted" in err


@pytest.mark.parametrize("error", [KeyboardInterrupt, EOFError])
@pytest.mark.parametrize("command", [["rehearse"], ["seal", "message.txt"]])
def test_leaving_the_hidden_prompt(ready, command, error, tmp_path, monkeypatch):
    def leave(question):
        raise error

    (tmp_path / "message.txt").write_text("Hello")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ready, "_ask_secret", leave)
    code, _, err = ready.run(*command)
    assert code == 1
    assert "Interrupted" in err
    assert ready.mail.sent == []


def test_an_armed_switch_is_not_changed(world):
    world.arm()
    before = {p.name: p.read_bytes() for p in world.state_dir.iterdir()}
    assert rehearse(world)[0] == 0
    assert {p.name: p.read_bytes() for p in world.state_dir.iterdir()} == before


def test_the_emails_are_direct_replies_to_the_monitored_person(ready):
    rehearse(ready)
    for _, message in ready.mail.sent:
        assert message["Reply-To"] == "alex@example.org"
        body = message.get_body().get_content()
        for secret in (SECRET_1, SECRET_2, SECRET_3):
            assert secret not in body


@pytest.mark.parametrize("secret", [SECRET_1, SECRET_2, SECRET_3])
def test_no_secret_is_accepted_as_an_argument(ready, secret, capsys):
    with pytest.raises(SystemExit):
        ready.run("rehearse", "--passphrase", secret)
