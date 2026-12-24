"""Local IMAP and SMTP servers for trying simple-dms without a real mailbox.

    python tests/integration/run_mail_servers.py DIRECTORY [--host 0.0.0.0] [--name mail.test]

DIRECTORY receives `ca.pem`, to trust with SSL_CERT_FILE, and each email sent by simple-dms in
`sent/`. Each .eml file placed in `inbox/` is delivered to the service account.
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from integration.imap_server import ImapServer
from integration.mail_tls import USER, Certificates, Inbox, smtp_server


class SavedInbox(Inbox):
    def __init__(self, directory):
        super().__init__()
        self.directory = directory

    async def handle_DATA(self, server, session, envelope):
        reply = await super().handle_DATA(server, session, envelope)
        number = len(self.messages)
        path = self.directory / f"{number:03}-{envelope.rcpt_tos[0]}.eml"
        path.write_bytes(envelope.content)
        print(f"sent: {path.name}", flush=True)
        return reply


def main():
    parser = argparse.ArgumentParser(description="Local mail servers for tests")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on")
    parser.add_argument("--name", default="localhost", help="name in the certificate")
    parser.add_argument("--password", default="test-password")
    parser.add_argument("--imap-port", type=int, default=9930)
    parser.add_argument("--smtp-port", type=int, default=4650)
    options = parser.parse_args()
    sent, inbox = options.directory / "sent", options.directory / "inbox"
    for path in (sent, inbox):
        path.mkdir(parents=True, exist_ok=True)
    certificates = Certificates(options.name)
    certificates.ca.cert_pem.write_to_path(options.directory / "ca.pem")
    imap = ImapServer(
        certificates.server_context(), USER, options.password, options.host, options.imap_port
    ).start()
    smtp = smtp_server(
        certificates,
        SavedInbox(sent),
        options.password,
        port=options.smtp_port,
        host=options.host,
    )
    smtp.start()
    print(f"ready: IMAP {options.imap_port}, SMTP {options.smtp_port}, login {USER}", flush=True)
    try:
        while True:
            for path in sorted(inbox.glob("*.eml")):
                imap.deliver(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
                path.rename(path.with_suffix(".delivered"))
                print(f"delivered: {path.name}", flush=True)
            time.sleep(0.5)
    except KeyboardInterrupt:
        smtp.stop()
        imap.stop()


if __name__ == "__main__":
    main()
