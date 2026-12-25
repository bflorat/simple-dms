from datetime import timedelta

import pytest

from helpers import SECRET_1, SECRET_3, START, toml
from integration.imap_server import Folder, ImapServer
from integration.mail_tls import HOST, USER, Certificates
from simple_dms import config as c
from simple_dms.mailbox import ImapMailbox, MailboxError, MailboxLoginRefused
from simple_dms.state import Position

HOUR = timedelta(hours=1)
SINCE = START - timedelta(days=2)


def email(sender="alex@example.org", title="simple-dms OK", body="blue horse", extra=""):
    return (
        f"From: {sender}\r\nSubject: {title}\r\n{extra}Message-ID: <{title}>\r\n\r\n{body}\r\n"
    ).encode()


@pytest.fixture(scope="module")
def certificates():
    return Certificates()


@pytest.fixture
def server(certificates):
    server = ImapServer(certificates.server_context(), USER, SECRET_3).start()
    yield server
    server.stop()


@pytest.fixture
def connect(server, certificates):
    def factory(trusted=True, timeout=2, **changes):
        settings = {"service_account__imap_host": HOST, "service_account__imap_port": server.port}
        config = c.parse(toml(**(settings | changes)))
        context = certificates.client_context() if trusted else None
        return ImapMailbox(config, context=context, timeout=timeout)

    return factory


def read(mailbox, positions=None, now=START, since=SINCE):
    return mailbox.read(positions or {}, since, now)


def test_an_empty_mailbox(connect):
    reading = read(connect())
    assert reading.received == ()
    assert reading.rejections == ()
    assert reading.positions == {"INBOX": Position(1, 0)}


def test_a_proof_of_life_is_found_with_its_reception_time(server, connect):
    uid = server.deliver(email(), START - HOUR)
    reading = read(connect())
    [received] = reading.received
    assert (received.purpose, received.received_at) == ("proof", START - HOUR)
    assert (received.folder, received.uid) == ("INBOX", uid)
    assert len(received.id) == 64
    assert reading.positions == {"INBOX": Position(1, uid)}


def test_a_status_request_is_found(server, connect):
    server.deliver(email(title="simple-dms status"), START)
    assert [r.purpose for r in read(connect()).received] == ["status"]


def test_a_future_reception_time_is_limited_to_now(server, connect):
    server.deliver(email(), START + HOUR)
    assert read(connect()).received[0].received_at == START


def test_reading_changes_nothing_on_the_server(server, connect):
    server.deliver(email(), START)
    read(connect())
    allowed = ("CAPABILITY", "LOGIN", "LIST", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT")
    assert all(command.startswith(allowed) for command in server.commands)
    fetches = [command for command in server.commands if "BODY" in command]
    assert fetches
    assert all("BODY.PEEK[" in command for command in fetches)


def test_only_new_emails_are_examined(server, connect):
    server.deliver(email(), START, uid=5)
    position = {"INBOX": Position(1, 5)}
    assert read(connect(), position).received == ()
    assert not any("FETCH" in command for command in server.commands)
    server.deliver(email(), START, uid=9)
    reading = read(connect(), position)
    assert [r.uid for r in reading.received] == [9]
    assert reading.positions == {"INBOX": Position(1, 9)}


def test_a_new_uidvalidity_makes_every_position_unknown(server, connect):
    server.folders["INBOX"].uidvalidity = 2
    server.deliver(email(), START, uid=3)
    reading = read(connect(), {"INBOX": Position(1, 50)})
    assert [r.uid for r in reading.received] == [3]
    assert reading.positions == {"INBOX": Position(2, 3)}


def test_the_search_period(server, connect):
    server.deliver(email(), START - timedelta(days=10))
    server.deliver(email(), START - timedelta(days=2))
    assert len(read(connect()).received) == 1
    assert len(read(connect(), since=START - timedelta(days=10)).received) == 2


@pytest.mark.parametrize("zone_hours", [-12, 14])
def test_the_time_zone_of_the_server_hides_nothing(server, connect, zone_hours):
    from datetime import timezone

    zone = timezone(timedelta(hours=zone_hours))
    server.deliver(email(), SINCE.astimezone(zone))
    assert read(connect()).received[0].received_at == SINCE


def test_the_junk_folder_is_added(server, connect):
    server.folders["Courrier ind&AOk-sirable"] = Folder(7, attributes="\\HasNoChildren \\Junk")
    server.folders["Other"] = Folder()
    server.deliver(email(), START, folder="Courrier ind&AOk-sirable")
    reading = read(connect())
    assert len(reading.received) == 1
    assert set(reading.positions) == {"INBOX", "Courrier ind&AOk-sirable"}


def test_the_folders_that_are_not_read_are_listed(server, connect):
    server.folders["Courrier ind&AOk-sirable"] = Folder(attributes="\\HasNoChildren \\UnMarked")
    server.folders["R&-D"] = Folder()
    server.folders['Say "a\\b"'] = Folder()
    server.folders["Archives"] = Folder()
    server.folders["Parent"] = Folder(attributes="\\Noselect")
    server.folders["Gone"] = Folder(attributes="\\NonExistent")
    server.folders["Bad &AAc- name"] = Folder()
    server.folders["Bad &!!!- name"] = Folder()
    server.folders["Bad &2AA- name"] = Folder()
    server.folders[f"About {SECRET_1}"] = Folder()
    mailbox = connect(service_account__folders=["INBOX", "Archives"])
    assert mailbox.other_folders == ()
    assert set(mailbox.latest()) == {"INBOX", "Archives"}
    names = ("Courrier indésirable", "R&D", 'Say "a\\b"')
    assert mailbox.other_folders == names
    # The names shown can be copied to the configuration.
    assert len(connect(service_account__folders=list(names)).latest()) == 3


def test_a_folder_described_incorrectly_is_ignored(server, connect):
    server.folders["Strange"] = Folder(attributes="\\Junk) (")
    server.folders["Spam"] = Folder()
    mailbox = connect()
    assert set(mailbox.latest()) == {"INBOX"}
    assert mailbox.other_folders == ("Spam",)


def test_a_folder_is_read_once(server, connect):
    server.folders["Junk"] = Folder(attributes="\\Junk")
    server.deliver(email(), START, folder="Junk")
    folders = ["inbox", "Junk", "INBOX"]
    assert len(read(connect(service_account__folders=folders)).received) == 1


def test_unusual_folder_names(server, connect):
    server.folders['Say "a\\b"'] = Folder()
    server.folders["&AMk-t&AOk- &- &ZeVnLIqe-"] = Folder()
    names = ['Say "a\\b"', "Été & 日本語"]
    assert len(read(connect(service_account__folders=names)).positions) == 2


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (email(sender="eve@example.org"), "sender"),
        (email(title="hello"), "title"),
        (email(extra="Auto-Submitted: auto-replied\r\n"), "automatic"),
    ],
)
def test_the_body_is_not_downloaded_when_headers_do_not_match(server, connect, content, reason):
    uid = server.deliver(content, START)
    reading = read(connect())
    assert reading.received == ()
    assert [(r.folder, r.uid, r.reason) for r in reading.rejections] == [("INBOX", uid, reason)]
    assert reading.positions["INBOX"].uid == uid
    assert not any("BODY.PEEK[]" in command for command in server.commands)


def test_a_missing_secret_is_rejected(server, connect):
    server.deliver(email(body="hello"), START)
    assert [r.reason for r in read(connect()).rejections] == ["secret"]


def padded(size):
    start = email()
    return start + b"x" * (size - len(start))


@pytest.mark.parametrize(("extra", "accepted"), [(-1, True), (0, True), (1, False)])
def test_the_maximum_size(server, connect, extra, accepted):
    server.deliver(padded(100 * 1024 + extra), START)
    reading = read(connect(mailbox__max_email_size="100KiB"))
    assert bool(reading.received) == accepted
    if not accepted:
        assert [r.reason for r in reading.rejections] == ["too_large"]
        assert not any("BODY" in command for command in server.commands)


def test_a_wrongly_announced_size_does_not_bypass_the_limit(server, connect):
    server.deliver(padded(300 * 1024), START, size=10)
    reading = read(connect(mailbox__max_email_size="100KiB"))
    assert [r.reason for r in reading.rejections] == ["too_large"]
    assert any(f"BODY.PEEK[]<0.{100 * 1024 + 1}>" in command for command in server.commands)


@pytest.mark.parametrize(("size", "accepted"), [(60 * 1024, True), (65 * 1024, False)])
def test_the_maximum_size_of_headers(server, connect, size, accepted):
    lines = "".join(f"X-{n}: {'x' * 1000}\r\n" for n in range(size // 1010))
    server.deliver(email(extra=lines), START)
    reading = read(connect())
    assert bool(reading.received) == accepted
    if not accepted:
        assert [r.reason for r in reading.rejections] == ["headers_too_large"]


def test_a_hostile_email_does_not_hide_a_valid_one(server, connect):
    server.deliver(b"\xff\x00\r\n\r\n" * 50, START)
    server.deliver(email(title='x" OK simple-dms\r\n A1 DELETE INBOX'), START)
    server.deliver(email(), START)
    reading = read(connect())
    assert len(reading.received) == 2
    assert len(reading.rejections) == 1
    assert not any("DELETE" in command for command in server.commands)


def test_many_emails_are_fetched_one_at_a_time(server, connect):
    for _ in range(200):
        server.deliver(email(), START)
    assert len(read(connect()).received) == 200
    fetches = [command for command in server.commands if "UID FETCH" in command]
    assert len(fetches) == 600
    assert not any("," in command or ":*" in command for command in fetches)


def test_a_deleted_email_is_skipped(server, connect, monkeypatch):
    server.deliver(email(), START)
    monkeypatch.setattr(server, "_fetch", lambda *_: None)
    reading = read(connect())
    assert reading.received == ()
    assert reading.positions["INBOX"].uid == 1


@pytest.mark.parametrize("fetch", [2, 3])
def test_an_email_deleted_while_it_is_examined_is_skipped(server, connect, monkeypatch, fetch):
    server.deliver(email(), START)
    original = server._fetch
    count = 0

    def disappearing(*arguments):
        nonlocal count
        count += 1
        if count < fetch:
            original(*arguments)

    monkeypatch.setattr(server, "_fetch", disappearing)
    assert read(connect()).received == ()


def test_an_unusable_junk_folder_name_is_ignored(server, connect):
    server.folders["Jun\x01k"] = Folder(attributes="\\Junk")
    assert set(read(connect()).positions) == {"INBOX"}


def fetch_reply(server, monkeypatch, text):
    monkeypatch.setattr(server, "_fetch", lambda connection, *_: server._send(connection, text))


@pytest.mark.parametrize(
    "text",
    [
        b'* 1 FETCH (UID 1 RFC822.SIZE 10 INTERNALDATE "yesterday")',
        b'* 1 FETCH (UID 1 RFC822.SIZE 10 INTERNALDATE "99-Jan-2027 12:00:00 +0000")',
        b"* 1 FETCH (UID 1 RFC822.SIZE 10)",
    ],
)
def test_an_incomprehensible_summary_is_an_error(server, connect, monkeypatch, text):
    server.deliver(email(), START)
    fetch_reply(server, monkeypatch, text)
    with pytest.raises(MailboxError):
        read(connect())


def test_a_download_without_content_is_an_error(server, connect, monkeypatch):
    server.deliver(email(), START)
    summary = b'* 1 FETCH (UID 1 RFC822.SIZE 10 INTERNALDATE " 1-Jan-2027 12:00:00 +0000")'
    fetch_reply(server, monkeypatch, summary)
    with pytest.raises(MailboxError):
        read(connect())


def test_latest_positions(server, connect):
    server.folders["Junk"] = Folder(4, attributes="\\Junk")
    server.deliver(email(), START - timedelta(days=300), uid=12)
    assert connect().latest() == {"INBOX": Position(1, 12), "Junk": Position(4, 0)}


# --- Failures ---------------------------------------------------------------------------------


def test_a_refused_login_is_distinguished(connect):
    with pytest.raises(MailboxLoginRefused) as error:
        read(connect(service_account__password="wrong-password"))
    assert not error.value.logged_in


@pytest.mark.parametrize("reply", ["NO [UNAVAILABLE] try later", "BAD x"])
def test_every_error_reply_to_the_login_is_a_refusal(server, connect, reply):
    server.faults["LOGIN"] = reply
    with pytest.raises(MailboxLoginRefused):
        connect().latest()


def test_a_missing_folder_is_an_error(connect):
    for use in (read, lambda mailbox: mailbox.latest()):
        with pytest.raises(MailboxError) as error:
            use(connect(service_account__folders=["Missing"]))
        assert error.value.logged_in
        assert not isinstance(error.value, MailboxLoginRefused)


def test_an_unknown_certificate_is_refused(server, connect):
    with pytest.raises(MailboxError) as error:
        read(connect(trusted=False))
    assert not error.value.logged_in
    assert server.commands == []


COMMANDS = ["CAPABILITY", "LOGIN", "LIST", "EXAMINE", "UID SEARCH", "UID FETCH"]


@pytest.mark.parametrize("command", COMMANDS)
def test_a_lost_connection_is_an_error(server, connect, command):
    server.deliver(email(), START)
    server.faults[command] = "drop"
    with pytest.raises(MailboxError) as error:
        read(connect())
    assert not isinstance(error.value, MailboxLoginRefused)
    assert error.value.logged_in == (command not in ("CAPABILITY", "LOGIN"))


@pytest.mark.parametrize("command", ["LOGIN", "UID FETCH"])
def test_a_silent_server_times_out(server, connect, command):
    server.deliver(email(), START)
    server.faults[command] = "hang"
    with pytest.raises(MailboxError):
        read(connect(timeout=0.2))


@pytest.mark.parametrize("command", ["LIST", "EXAMINE", "UID SEARCH", "UID FETCH"])
def test_an_error_reply_is_an_error(server, connect, command):
    server.deliver(email(), START)
    server.faults[command] = "NO sorry"
    with pytest.raises(MailboxError):
        read(connect())


@pytest.mark.parametrize("command", ["EXAMINE", "UID SEARCH", "UID FETCH"])
def test_incomprehensible_replies_are_errors(server, connect, command):
    server.deliver(email(), START)
    server.faults[command] = "garbage"
    with pytest.raises(MailboxError):
        read(connect())


def test_a_lost_connection_while_leaving_is_ignored(server, connect):
    server.faults["LOGOUT"] = "drop"
    assert read(connect()).positions


def test_errors_are_cleaned(server, connect):
    server.faults["EXAMINE"] = f"NO \x1b[2J {SECRET_3} {SECRET_1} {'x' * 1000}"
    with pytest.raises(MailboxError) as error:
        read(connect())
    text = str(error.value)
    assert "\x1b" not in text
    assert SECRET_1 not in text
    assert SECRET_3 not in text
    assert len(text) <= 300
