"""Encrypted PDF (final.pdf) and its verification file (final.check).

The encryption is done by fpdf2 and cryptography. See research.md R1 and R9.
"""

import hashlib
import hmac
import json
import secrets
import unicodedata
from collections.abc import Iterable, Sequence
from pathlib import Path

from fontTools.ttLib import TTFont, TTLibError
from fpdf import FPDF
from fpdf.enums import EncryptionMethod

from simple_dms.i18n import E_, N_

FONT = Path(__file__).parent / "fonts" / "NotoSans-Regular.ttf"
MAX_PDF_SIZE = 700 * 1024
VERSION = 1
SCRYPT_N = 2**17
SCRYPT_R = 8
SCRYPT_P = 1
_MAX_SCRYPT_N = 2**20
_SCRIPTS = (
    "LATIN", "GREEK", "CYRILLIC", "CJK", "IDEOGRAPHIC", "HIRAGANA", "KATAKANA",
    "KATAKANA-HIRAGANA", "HALFWIDTH", "FULLWIDTH", "HANGUL", "MICRO", "FEMININE", "MASCULINE",
)  # fmt: skip


UNUSABLE_FONT = E_("the font {name} cannot be used")


class SealedError(Exception):
    """The message cannot be encrypted, or its files are damaged. Contains no secret."""


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    return text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)


def _supported(character: str) -> bool:
    """Characters that need no complex layout. Fonts are checked separately."""
    category = unicodedata.category(character)
    if category[0] in "CM" or category in ("Zl", "Zp"):
        return False
    if unicodedata.bidirectional(character) in ("R", "AL", "AN"):
        return False
    if category[0] == "L":
        return unicodedata.name(character, "").split(" ")[0] in _SCRIPTS
    return True


def _font_characters(paths: Iterable[Path]) -> set[int]:
    known: set[int] = set()
    for path in paths:
        try:
            with TTFont(path, fontNumber=0) as font:
                known.update(font.getBestCmap() or {})
        except (OSError, TTLibError) as error:
            raise SealedError(UNUSABLE_FONT.format(name=path.name)) from error
    return known


def refused_characters(text: str, extra_fonts: Sequence[Path] = ()) -> list[str]:
    """Characters that recipients would not see correctly, in order of appearance."""
    known = _font_characters([FONT, *extra_fonts])
    return [
        c
        for c in dict.fromkeys(_clean(text))
        if c != "\n" and not (_supported(c) and ord(c) in known)
    ]


def create_pdf(text: str, passphrase: str, extra_fonts: Sequence[Path] = ()) -> bytes:
    if refused_characters(text, extra_fonts):
        raise SealedError(N_("the message contains characters that cannot be displayed"))
    pdf = FPDF(format="A4")
    pdf.set_margin(20)
    pdf.add_font("main", fname=FONT)
    for number, path in enumerate(extra_fonts):
        pdf.add_font(f"extra{number}", fname=path)
    pdf.set_fallback_fonts([f"extra{number}" for number in range(len(extra_fonts))])
    pdf.set_font("main", size=12)
    pdf.set_encryption(
        owner_password=secrets.token_hex(32),
        user_password=passphrase,
        encryption_method=EncryptionMethod.AES_256,
    )
    pdf.add_page()
    pdf.multi_cell(w=0, h=7, text=_clean(text), align="L")
    return bytes(pdf.output())


def _hmac(pdf: bytes, passphrase: str, salt: bytes, n: int, r: int, p: int) -> str:
    memory = 128 * r * (n + p + 2)
    key = hashlib.scrypt(passphrase.encode(), salt=salt, n=n, r=r, p=p, maxmem=memory, dklen=32)
    return hmac.new(key, pdf, hashlib.sha256).hexdigest()


def create_check(pdf: bytes, passphrase: str) -> bytes:
    salt = secrets.token_bytes(16)
    data = {
        "version": VERSION,
        "pdf_sha256": hashlib.sha256(pdf).hexdigest(),
        "salt": salt.hex(),
        "scrypt_n": SCRYPT_N,
        "scrypt_r": SCRYPT_R,
        "scrypt_p": SCRYPT_P,
        "pdf_hmac": _hmac(pdf, passphrase, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P),
    }
    return (json.dumps(data, indent=1) + "\n").encode()


def _is_hexadecimal(value: object, size: int) -> bool:
    return (
        isinstance(value, str) and len(value) == size and not set(value) - set("0123456789abcdef")
    )


def _load_check(content: bytes) -> dict:
    try:
        data = json.loads(content)
    except (ValueError, RecursionError) as error:
        raise SealedError(N_("final.check cannot be read")) from error
    names = {"version", "pdf_sha256", "salt", "scrypt_n", "scrypt_r", "scrypt_p", "pdf_hmac"}
    if not isinstance(data, dict) or set(data) != names:
        raise SealedError(N_("final.check is damaged"))
    numbers = [data[name] for name in ("version", "scrypt_n", "scrypt_r", "scrypt_p")]
    if not all(type(number) is int for number in numbers) or data["version"] != VERSION:
        raise SealedError(N_("final.check has an unknown version or invalid values"))
    n = data["scrypt_n"]
    if (
        not 2 <= n <= _MAX_SCRYPT_N
        or n & (n - 1)
        or not 1 <= data["scrypt_r"] <= 32
        or not 1 <= data["scrypt_p"] <= 16
        or not _is_hexadecimal(data["pdf_sha256"], 64)
        or not _is_hexadecimal(data["pdf_hmac"], 64)
        or not _is_hexadecimal(data["salt"], 32)
    ):
        raise SealedError(N_("final.check contains invalid values"))
    return data


def verify_checksum(pdf: bytes, check: bytes) -> None:
    """Detect a damaged PDF or mismatched files, without knowing SECRET_2."""
    if hashlib.sha256(pdf).hexdigest() != _load_check(check)["pdf_sha256"]:
        raise SealedError(N_("final.pdf does not match final.check"))


def matches_passphrase(pdf: bytes, check: bytes, passphrase: str) -> bool:
    """Whether `passphrase` is the one used to create this PDF."""
    data = _load_check(check)
    expected = _hmac(
        pdf,
        passphrase,
        bytes.fromhex(data["salt"]),
        data["scrypt_n"],
        data["scrypt_r"],
        data["scrypt_p"],
    )
    return hmac.compare_digest(expected, data["pdf_hmac"])
