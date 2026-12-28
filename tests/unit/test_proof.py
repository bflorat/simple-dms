from pathlib import Path

import pytest

from helpers import toml
from simple_dms import config as c
from simple_dms import messages, proof
from simple_dms.i18n import LANGUAGES

EMAILS = Path(__file__).parents[1] / "fixtures" / "emails"
CONFIG = c.parse(toml())


def raw(headers=(), body="blue horse", **changes):
    base = {"From": "alex@example.org", "To": "switch@example.org", "Subject": "simple-dms OK"}
    values = base | {name.replace("_", "-"): value for name, value in changes.items()}
    lines = [f"{name}: {value}" for name, value in values.items() if value is not None]
    return "\r\n".join([*lines, *headers, "", body]).encode()


def classify(content, config=CONFIG):
    """Same order as the mailbox: headers alone, then the complete email."""
    headers = content.partition(b"\r\n\r\n")[0] + b"\r\n\r\n"
    purpose = proof.check_headers(headers, config)
    proof.check_body(content, config)
    return purpose


def reason(content, config=CONFIG):
    with pytest.raises(proof.Rejected) as rejected:
        classify(content, config)
    return rejected.value.reason


@pytest.mark.parametrize("name", ["plain", "html", "alternative", "base64_utf16"])
def test_accepted_samples(name):
    assert classify((EMAILS / f"{name}.eml").read_bytes()) == "proof"


@pytest.mark.parametrize("name", ["bounce", "vacation"])
def test_automatic_samples(name):
    assert reason((EMAILS / f"{name}.eml").read_bytes()) == "automatic"


@pytest.mark.parametrize(
    "header",
    [
        "Auto-Submitted: auto-replied",
        "Auto-Submitted: AUTO-GENERATED; x=y",
        "Return-Path: <>",
        "Return-Path:  < >",
        "Content-Type: Multipart/Report; boundary=x",
        "Precedence: auto_reply",
        "Precedence: Bulk",
        "Precedence: junk",
        "X-Autoreply: yes",
    ],
)
def test_automatic_emails_are_rejected(header):
    assert reason(raw([header])) == "automatic"


@pytest.mark.parametrize("header", ["Auto-Submitted: no", "Return-Path: <a@b.org>", "Precedence: "])
def test_normal_headers_are_accepted(header):
    assert classify(raw([header])) == "proof"


@pytest.mark.parametrize(
    "sender",
    [
        "eve@example.org",
        "alex@example.org.evil.org",
        '"alex@example.org" <eve@example.org>',
        "alex@example.org, eve@example.org",
        "eve@example.org, alex@example.org",
        "",
        None,
        "\u212aim@example.org",
        "alex",
    ],
)
def test_other_senders_are_rejected(sender):
    assert reason(raw(From=sender)) == "sender"


def test_two_from_headers_are_rejected():
    assert reason(raw(["From: alex@example.org"])) == "sender"


def test_a_look_alike_address_is_rejected():
    config = c.parse(toml(monitored_person__address="kim2@example.org"))
    assert classify(raw(From="KIM2@example.org"), config) == "proof"
    assert reason(raw(From="=?utf-8?q?=E2=84=AAim2=40example=2Eorg?="), config) == "sender"


@pytest.mark.parametrize(
    "title",
    [
        "simple-dms OK",
        "SIMPLE-DMS ok",
        "ok, simple-dms!",
        "Re: Tr: AW: [simple-dms] OK? 3 days left",
        "OK simple-dms status",
    ],
)
def test_proof_of_life_titles(title):
    assert classify(raw(Subject=title)) == "proof"


@pytest.mark.parametrize(
    "title",
    [
        "simple-dms status",
        "  Simple-DMS  STATUS ",
        "Re: simple-dms status",
        "Fwd: Simple-dms status",
        "Re: [simple-dms] Status of the switch",
        "status, simple-dms please",
    ],
)
def test_status_titles(title):
    assert classify(raw(Subject=title)) == "status"


@pytest.mark.parametrize(
    "title",
    [
        "simple-dms token", "simple-dms", "OK", "simple dms OK", "status", "", None,
        "simple-dmsOK", "simple-dms O K", "simple dms status", "simple-dms statuses",
    ],
)  # fmt: skip
def test_other_titles_are_rejected(title):
    assert reason(raw(Subject=title)) == "title"


def test_two_titles_are_rejected():
    assert reason(raw(["Subject: x"])) == "title"


@pytest.mark.parametrize("language", LANGUAGES)
def test_replies_to_alerts_in_every_language(language):
    from datetime import timedelta

    from helpers import START
    from simple_dms import engine
    from simple_dms.state import State

    config = c.parse(toml(monitored_person__language=language))
    state = engine.restart(State(status="armed"), config.timing, START)
    alert = messages.alert(config, state, START + timedelta(days=10))
    assert classify(raw(Subject=f"Re: {alert.subject}"), config) == "proof"


@pytest.mark.parametrize(
    "body",
    ["blue horse", "BLUE HORSE", "Blue\r\n  horse", "x blue\u00a0horse x", "ｂｌｕｅ horse"],
)
def test_the_secret_is_recognized(body):
    assert classify(raw(body=body, Content_Type="text/plain; charset=utf-8")) == "proof"


@pytest.mark.parametrize("body", ["", "blue", "horse blue", "blue-horse"])
def test_a_missing_secret_is_rejected(body):
    assert reason(raw(body=body)) == "secret"


def test_an_unknown_encoding_does_not_prevent_recognition():
    assert classify(raw(Content_Type="text/plain; charset=unknown-9")) == "proof"


@pytest.mark.parametrize(
    "content",
    [
        "<script>blue horse</script>",
        "<style>blue horse</style>",
        "<!-- blue horse -->",
        '<a href="https://example.org/bluehorse" title="blue horse">x</a>',
        '<img alt="blue horse" src="https://example.org/x.png">',
    ],
)
def test_only_visible_html_text_is_read(content):
    assert reason(raw(body=content, Content_Type="text/html")) == "secret"


def multipart(*parts, kind="mixed"):
    body = "".join(f"--b\r\n{part}\r\n" for part in parts) + "--b--\r\n"
    return raw(body=body, MIME_Version="1.0", Content_Type=f'multipart/{kind}; boundary="b"')


@pytest.mark.parametrize(
    "part",
    [
        "Content-Type: text/plain\r\nContent-Disposition: attachment\r\n\r\nblue horse",
        'Content-Type: text/plain\r\nContent-Disposition: inline; filename="a"\r\n\r\nblue horse',
        "Content-Type: application/pdf\r\n\r\nblue horse",
        "Content-Type: message/rfc822\r\n\r\nSubject: x\r\n\r\nblue horse",
    ],
)
def test_attachments_are_ignored(part):
    assert reason(multipart(part)) == "secret"


def test_too_many_parts_are_rejected():
    part = "Content-Type: text/plain\r\n\r\nblue horse"
    assert classify(multipart(*[part] * 99)) == "proof"
    assert reason(multipart(*[part] * 100)) == "too_many_parts"


def nested(depth):
    opening = "".join(
        f'Content-Type: multipart/mixed; boundary="b{n}"\r\n\r\n--b{n}\r\n' for n in range(depth)
    )
    head, _, rest = opening.partition("\r\n\r\n")
    return raw([head], body=rest + "Content-Type: text/plain\r\n\r\nblue horse")


@pytest.mark.parametrize("depth", [150, 3000])
def test_deep_nesting_is_rejected(depth):
    assert reason(nested(depth)) in ("too_many_parts", "malformed")


@pytest.mark.parametrize(
    "title",
    [
        'simple-dms OK" NOOP\r\n A1 DELETE INBOX',
        "simple-dms OK (?:a+)+$ .* [",
        "=?utf-8?q?simple-dms_OK=0D=0ABcc:_eve@example.org?=",
    ],
)
def test_hostile_titles_are_only_compared(title):
    assert classify(raw(Subject=title)) == "proof"


def test_an_unreadable_email_is_rejected(monkeypatch):
    def broken(*args, **kwargs):
        raise RecursionError

    monkeypatch.setattr(proof, "message_from_bytes", broken)
    assert reason(raw()) == "malformed"


@pytest.mark.parametrize(
    "content",
    [b"", b"\xff\xfe\x00", b"\r\n\r\n", b"From: \xff\xff\r\nSubject: \xff\r\n\r\n\xff"],
)
def test_garbage_is_rejected(content):
    with pytest.raises(proof.Rejected):
        classify(content)


def test_the_reason_never_contains_the_email():
    for content in (raw(From="eve@example.org"), raw(Subject="hello"), raw(body="hello")):
        assert reason(content) in proof.REASONS


def test_request_identifiers():
    first = proof.identifier(raw(["Message-ID: <a@b>"]), "INBOX", 1, 2)
    assert first == proof.identifier(raw(["Message-ID: <a@b>"]), "Junk", 3, 4)
    assert first != proof.identifier(raw(["Message-ID: <c@b>"]), "INBOX", 1, 2)
    without = proof.identifier(raw(), "INBOX", 1, 2)
    assert without != proof.identifier(raw(), "INBOX", 1, 3)
    long = proof.identifier(raw([f"Message-ID: <{'x' * 5000}@b>"]), "INBOX", 1, 2)
    assert len(first) == len(without) == len(long) == 64


def test_an_unusual_identifier_does_not_prevent_recognition(monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError

    expected = proof.identifier(raw(), "INBOX", 1, 2)
    monkeypatch.setattr(proof, "message_from_bytes", broken)
    assert proof.identifier(raw(["Message-ID: <a@b>"]), "INBOX", 1, 2) == expected


def test_a_text_part_without_content_is_ignored():
    assert reason(raw(body="--b--", Content_Type='text/plain; boundary="b"')) == "secret"
