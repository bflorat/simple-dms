"""Shared fixtures. Tests may only open local connections."""

import socket

import pytest

_connect = socket.socket.connect
_LOCAL = {"127.0.0.1", "::1", "localhost"}


def _local_connect(self, address):
    if self.family != socket.AF_UNIX and address[0] not in _LOCAL:
        raise AssertionError(f"non-local network connection refused: {address}")
    return _connect(self, address)


@pytest.fixture(autouse=True)
def only_local_connections(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", _local_connect)


@pytest.fixture(autouse=True)
def neutral_environment(monkeypatch):
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG", "KUBERNETES_SERVICE_HOST"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def world(tmp_path):
    from fakes import World

    return World(tmp_path)


@pytest.fixture(autouse=True)
def fast_scrypt(monkeypatch):
    from simple_dms import sealed

    monkeypatch.setattr(sealed, "SCRYPT_N", 2**10)
