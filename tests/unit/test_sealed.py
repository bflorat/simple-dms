import json
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PasswordType, PdfReader

from helpers import SECRET_2
from simple_dms import sealed

FONT = Path(sealed.__file__).parent / "fonts" / "NotoSans-Regular.ttf"
MESSAGE = (
    "Dear Sam,\n\nThe key is under the blue pot.\nÇa va ? Größe, Žluťoučký kůň, ğış\n"
    "Καλημέρα\nПривіт, їжак — «так» €\n"
)


def read(pdf, passphrase=SECRET_2):
    reader = PdfReader(BytesIO(pdf))
    assert reader.is_encrypted
    if reader.decrypt(passphrase) == PasswordType.NOT_DECRYPTED:
        return None
    return "\n".join(page.extract_text() for page in reader.pages)


def lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


def test_the_message_is_recovered_exactly():
    assert lines(read(sealed.create_pdf(MESSAGE, SECRET_2))) == lines(MESSAGE)


def test_long_messages_continue_on_other_pages():
    words = [f"word{n}" for n in range(3000)]
    pdf = sealed.create_pdf(" ".join(words), SECRET_2)
    assert read(pdf).split() == words
    assert len(PdfReader(BytesIO(pdf), password=SECRET_2).pages) > 1


def test_aes_256_is_used():
    encryption = PdfReader(BytesIO(sealed.create_pdf("Hello", SECRET_2))).trailer["/Encrypt"]
    assert encryption["/R"] == 6
    assert encryption["/Length"] == 256


def test_a_wrong_passphrase_does_not_open_the_message():
    pdf = sealed.create_pdf(MESSAGE, SECRET_2)
    assert read(pdf, SECRET_2.lower()) is None
    assert read(pdf, "") is None
    assert b"blue pot" not in pdf
    assert SECRET_2.encode() not in pdf


@pytest.mark.parametrize("passphrase", ["x" * 127, " !\"#$%&'()*+,-./~ab"])
def test_every_accepted_passphrase_opens_the_message(passphrase):
    assert "Hello" in read(sealed.create_pdf("Hello", passphrase), passphrase)


@pytest.mark.parametrize(
    ("text", "refused"),
    [
        ("Hello\tworld\r\nnext", []),
        ("e\u0301", []),
        ("مرحبا", ["م", "ر", "ح", "ب", "ا"]),
        ("नमस्ते", ["न", "म", "स", "्", "त", "े"]),
        ("שלום", ["ש", "ל", "ו", "ם"]),
        ("a\x00b\x1b", ["\x00", "\x1b"]),
        ("日本", ["日", "本"]),
        ("😀😀", ["😀"]),
        ("a\u202eb", ["\u202e"]),
        ("q\u0308", ["\u0308"]),
    ],
)
def test_characters_that_would_be_wrong_are_listed(text, refused):
    assert sealed.refused_characters(text) == refused
    if refused:
        with pytest.raises(sealed.SealedError):
            sealed.create_pdf(text, SECRET_2)


@pytest.fixture
def japanese_font(tmp_path):
    """A small font whose 'Japanese' glyphs are copies of a Latin one."""
    from fontTools.subset import Subsetter
    from fontTools.ttLib import TTFont

    font = TTFont(FONT)
    subsetter = Subsetter()
    subsetter.populate(text="Aabc")
    subsetter.subset(font)
    for table in font["cmap"].tables:
        table.cmap = {ord("日"): "A", ord("本"): "a"}
    path = tmp_path / "japanese.ttf"
    font.save(path)
    return path


def test_an_extra_font_adds_its_characters(japanese_font):
    assert sealed.refused_characters("Hello 日本", [japanese_font]) == []
    pdf = sealed.create_pdf("Hello 日本", SECRET_2, [japanese_font])
    assert lines(read(pdf)) == ["Hello 日本"]


def test_an_extra_font_never_allows_unsupported_scripts(tmp_path):
    from fontTools.ttLib import TTFont

    font = TTFont(FONT)
    for table in font["cmap"].tables:
        if table.isUnicode():
            table.cmap[ord("م")] = "A"
    path = tmp_path / "arabic.ttf"
    font.save(path)
    assert sealed.refused_characters("م", [path]) == ["م"]


def test_an_unusable_font_is_an_error(tmp_path):
    path = tmp_path / "bad.ttf"
    for content in (None, b"not a font"):
        if content:
            path.write_bytes(content)
        with pytest.raises(sealed.SealedError):
            sealed.refused_characters("a", [path])


# --- final.check ------------------------------------------------------------------------------


@pytest.fixture
def pair():
    pdf = sealed.create_pdf("Hello", SECRET_2)
    return pdf, sealed.create_check(pdf, SECRET_2)


def test_the_check_file_matches(pair):
    sealed.verify_checksum(*pair)
    assert sealed.matches_passphrase(*pair, SECRET_2)
    assert not sealed.matches_passphrase(*pair, SECRET_2 + "x")


def test_the_check_file_does_not_reveal_the_passphrase(pair):
    data = json.loads(pair[1])
    assert set(data) == {
        "version", "pdf_sha256", "salt", "scrypt_n", "scrypt_r", "scrypt_p", "pdf_hmac",
    }  # fmt: skip
    assert SECRET_2.encode() not in pair[1]


def test_each_salt_is_new():
    first, second = (json.loads(sealed.create_check(b"x", SECRET_2)) for _ in range(2))
    assert first["salt"] != second["salt"]
    assert first["pdf_hmac"] != second["pdf_hmac"]


def test_a_damaged_pdf_is_detected_without_the_passphrase(pair):
    pdf, check = pair
    with pytest.raises(sealed.SealedError):
        sealed.verify_checksum(pdf[:-1] + b"x", check)


@pytest.mark.parametrize(
    "change",
    [
        {"version": 2},
        {"version": True},
        {"version": None},
        {"pdf_sha256": "00"},
        {"pdf_sha256": 5},
        {"salt": "xyz"},
        {"salt": ""},
        {"scrypt_n": 1000},
        {"scrypt_n": 2**30},
        {"scrypt_n": "1024"},
        {"scrypt_r": 0},
        {"scrypt_p": 100},
        {"pdf_hmac": "0"},
        {"pdf_hmac": None},
        {"extra": 1},
    ],
)
def test_an_invalid_check_file_is_refused(pair, change):
    pdf, check = pair
    data = json.loads(check) | change
    data = {key: value for key, value in data.items() if value is not None}
    with pytest.raises(sealed.SealedError):
        sealed.verify_checksum(pdf, json.dumps(data).encode())


@pytest.mark.parametrize("content", [b"", b"[]", b"\xff"])
def test_an_unreadable_check_file_is_refused(pair, content):
    with pytest.raises(sealed.SealedError):
        sealed.verify_checksum(pair[0], content)


def test_a_changed_hmac_or_salt_does_not_match(pair):
    pdf, check = pair
    for name in ("pdf_hmac", "salt"):
        data = json.loads(check)
        data[name] = "0" * len(data[name])
        assert not sealed.matches_passphrase(pdf, json.dumps(data).encode(), SECRET_2)
