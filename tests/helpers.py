"""Builders shared by the tests."""

import copy
from datetime import UTC, datetime

START = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
SECRET_1 = "blue horse"
SECRET_2 = "Seven green boats cross 4 rivers"
SECRET_3 = "app-password-xyz"

BASE = {
    "service_account": {
        "address": "switch@example.org",
        "username": "switch@example.org",
        "password": SECRET_3,
        "imap_host": "imap.example.org",
        "imap_port": 993,
        "smtp_host": "smtp.example.org",
        "smtp_port": 465,
        "smtp_security": "tls",
        "folders": ["INBOX"],
    },
    "monitored_person": {
        "name": "Alex",
        "address": "alex@example.org",
        "language": "en",
        "timezone": "Europe/Paris",
        "secret": SECRET_1,
    },
    "recipients": [
        {"address": "sam@example.org", "language": "en"},
        {"address": "kim@example.org", "language": "en"},
    ],
}


def settings(**changes):
    """Base settings; keys such as timing__countdown replace one value, None removes it."""
    data = copy.deepcopy(BASE)
    for path, value in changes.items():
        *tables, key = path.split("__")
        target = data
        for table in tables:
            target = target.setdefault(table, {})
        if value is None:
            target.pop(key, None)
        else:
            target[key] = value
    return data


def _value(value):
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    escaped = "".join(
        f"\\u{ord(c):04x}" if ord(c) < 32 or ord(c) == 127 or c in '"\\' else c for c in value
    )
    return f'"{escaped}"'


def to_toml(data) -> str:
    lines = [f"{k} = {_value(v)}" for k, v in data.items() if not _is_table(v)]
    for name, content in data.items():
        if isinstance(content, dict):
            lines.append(f"[{name}]")
            lines += [f"{k} = {_value(v)}" for k, v in content.items()]
        elif _is_table(content):
            for item in content:
                lines.append(f"[[{name}]]")
                lines += [f"{k} = {_value(v)}" for k, v in item.items()]
    return "\n".join(lines) + "\n"


def _is_table(value):
    return isinstance(value, dict) or (
        isinstance(value, list) and bool(value) and isinstance(value[0], dict)
    )


def toml(**changes) -> bytes:
    return to_toml(settings(**changes)).encode()
