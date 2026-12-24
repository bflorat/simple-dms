"""Certificates and a local SMTP server for the tests."""

import socket
import ssl
import warnings

import trustme
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult

HOST = "localhost"
USER = "switch@example.org"


class Certificates:
    def __init__(self, host=HOST):
        self.ca = trustme.CA()
        self.server = self.ca.issue_cert(host)

    def server_context(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.server.configure_cert(context)
        return context

    def client_context(self):
        context = ssl.create_default_context()
        self.ca.configure_trust(context)
        return context


class Inbox:
    """Records accepted emails; replies can be scripted."""

    def __init__(self):
        self.messages = []
        self.data_reply = "250 OK"
        self.recipient_reply = "250 OK"
        self.login_reply = None  # reply to a refused login; None is the usual one
        self.refuse_logins = False

    async def handle_RCPT(self, server, session, envelope, address, options):
        if self.recipient_reply.startswith("250"):
            envelope.rcpt_tos.append(address)
        return self.recipient_reply

    async def handle_DATA(self, server, session, envelope):
        if self.data_reply.startswith("250"):
            self.messages.append(envelope)
        return self.data_reply


class _ImplicitTls(Controller):
    def __init__(self, handler, context, **options):
        super().__init__(handler, ssl_context=context, **options)

    def factory(self):
        with warnings.catch_warnings():  # aiosmtpd does not know that the connection uses TLS
            warnings.simplefilter("ignore")
            return super().factory()


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as probe:
        return probe.getsockname()[1]


def smtp_server(certificates, inbox, password, security="tls", port=0, host="127.0.0.1"):
    def authenticate(server, session, envelope, mechanism, data):
        valid = data.login == USER.encode() and data.password == password.encode()
        valid = valid and not inbox.refuse_logins
        return AuthResult(success=valid, handled=False, message=inbox.login_reply)

    options = {
        "hostname": host,
        "port": port or free_port(),
        "authenticator": authenticate,
        "auth_required": True,
        "server_hostname": HOST,
    }
    context = certificates.server_context()
    if security == "tls":
        return _ImplicitTls(inbox, context, auth_require_tls=False, **options)
    return Controller(inbox, tls_context=context, require_starttls=True, **options)
