"""Small scripted IMAP server over TLS. It implements only what simple-dms uses."""

import contextlib
import re
import socket
import socketserver
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass
class Message:
    content: bytes
    received_at: datetime
    announced_size: int | None = None


@dataclass
class Folder:
    uidvalidity: int = 1
    messages: dict[int, Message] = field(default_factory=dict)
    attributes: str = "\\HasNoChildren"


class ImapServer:
    """`faults` maps a command name to "drop", "hang", "garbage" or a complete status reply."""

    def __init__(self, context, username, password, host="127.0.0.1", port=0):
        self.context = context
        self.username, self.password = username, password
        self.folders = {"INBOX": Folder()}
        self.faults = {}
        self.commands = []
        self.stopping = threading.Event()
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                outer._serve(self)

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

            def get_request(self):
                connection, address = super().get_request()
                connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                return connection, address

            def finish_request(self, request, client_address):
                try:
                    secure = outer.context.wrap_socket(request, server_side=True)
                except OSError:
                    return
                with secure, contextlib.suppress(OSError):
                    super().finish_request(secure, client_address)

            def handle_error(self, request, client_address):
                raise

        self._server = Server((host, port), Handler)
        self.port = self._server.server_address[1]

    def start(self):
        threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()
        return self

    def stop(self):
        self.stopping.set()
        self._server.shutdown()
        self._server.server_close()

    def deliver(self, content, received_at=None, folder="INBOX", uid=None, size=None):
        messages = self.folders[folder].messages
        uid = uid or max(messages, default=0) + 1
        messages[uid] = Message(content, received_at or datetime.now(UTC), size)
        return uid

    def _serve(self, connection):
        self._current = None
        selected = None
        self._send(connection, b"* OK ready")
        for line in connection.rfile:
            tag, _, command = line.decode("utf-8", "replace").strip().partition(" ")
            self.commands.append(command)
            words = command.split(" ")
            name = " ".join(words[:2]).upper() if words[0].upper() == "UID" else words[0].upper()
            fault = self.faults.get(name) or self.faults.get(command)
            if fault == "drop":
                connection.connection.shutdown(socket.SHUT_RDWR)
                return
            if fault == "hang":
                self.stopping.wait(5)
                return
            if fault == "garbage":
                self._send(connection, b"* 1 FETCH (\xff\xff)")
                self._send(connection, b"* SEARCH x y")
                self._send(connection, f"{tag} OK done".encode())
                continue
            if fault:
                self._send(connection, f"{tag} {fault}".encode())
                continue
            if name == "LOGOUT":
                self._send(connection, b"* BYE")
                self._send(connection, f"{tag} OK bye".encode())
                return
            selected, reply = self._answer(connection, name, command, selected)
            self._send(connection, f"{tag} {reply}".encode())

    def _answer(self, connection, name, command, selected):
        arguments = [
            quoted.replace('\\"', '"').replace("\\\\", "\\") if quoted else plain
            for quoted, plain in re.findall(r'"((?:[^"\\]|\\.)*)"|(\S+)', command)
        ]
        if name == "CAPABILITY":
            self._send(connection, b"* CAPABILITY IMAP4rev1")
        elif name == "LOGIN":
            if arguments[1:] != [self.username, self.password]:
                return selected, "NO [AUTHENTICATIONFAILED] invalid credentials"
        elif name == "LIST":
            for folder, data in self.folders.items():
                escaped = folder.replace("\\", "\\\\").replace('"', '\\"')
                self._send(connection, f'* LIST ({data.attributes}) "/" "{escaped}"'.encode())
        elif name == "EXAMINE":
            folder = self.folders.get(arguments[1])
            if folder is None:
                return None, "NO no such folder"
            self._send(connection, f"* {len(folder.messages)} EXISTS".encode())
            self._send(connection, f"* OK [UIDVALIDITY {folder.uidvalidity}]".encode())
            return folder, "OK [READ-ONLY] done"
        elif name == "UID SEARCH":
            self._send(connection, self._search(selected, command))
        elif name == "UID FETCH":
            self._fetch(connection, selected, int(arguments[2]), command)
        else:
            return selected, "BAD unknown command"
        return selected, "OK done"

    @staticmethod
    def _search(folder, command):
        lowest = re.search(r"UID (\d+):\*", command)
        since = re.search(r"SINCE (\S+)", command)
        found = []
        for uid, message in sorted(folder.messages.items()):
            newest = uid == max(folder.messages)  # "n:*" always includes the newest one
            if lowest and uid < int(lowest[1]) and not newest:
                continue
            if (
                since
                and message.received_at.date() < datetime.strptime(since[1], "%d-%b-%Y").date()
            ):
                continue
            found.append(str(uid))
        return " ".join(["* SEARCH", *found]).encode()

    def _fetch(self, connection, folder, uid, command):
        message = folder.messages.get(uid)
        if message is None:
            return
        if "RFC822.SIZE" in command:
            size = message.announced_size
            size = len(message.content) if size is None else size
            date = message.received_at.strftime("%d-%b-%Y %H:%M:%S %z")
            text = f'* 1 FETCH (UID {uid} RFC822.SIZE {size} INTERNALDATE "{date}")'
            self._send(connection, text.encode())
            return
        section, limit = re.search(r"BODY\.PEEK\[(\w*)\]<0\.(\d+)>", command).groups()
        content = message.content
        if section == "HEADER":
            content = content.partition(b"\r\n\r\n")[0] + b"\r\n\r\n"
        content = content[: int(limit)]
        self._send(
            connection,
            f"* 1 FETCH (UID {uid} BODY[{section}]<0> {{{len(content)}}}\r\n".encode()
            + content
            + b")",
        )

    @staticmethod
    def _send(connection, line):
        connection.wfile.write(line + b"\r\n")
        connection.wfile.flush()
