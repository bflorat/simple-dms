"""Status requests by email: spec.md user story 8, FR-044 to FR-047."""

from datetime import timedelta

import pytest

from helpers import SECRET_3, START, toml
from integration.imap_server import ImapServer
from integration.mail_tls import HOST, USER, Certificates
from simple_dms import config as c
from simple_dms.mailbox import ImapMailbox

DAY = timedelta(days=1)
REPLY = "[simple-dms] Status of the switch"
CONFIRMATION = "[simple-dms] Proof of life accepted"
INTERRUPTION = "[simple-dms] Final delivery interrupted"


@pytest.fixture
def armed(world):
    world.arm()
    world.clock.advance(days=1)
    return world


@pytest.fixture
def due(world):
    world.arm()
    world.until_deadline()
    world.mail.sent.clear()
    return world


def request(world, **options):
    world.mailbox.receive("status", **options)


def countdown(world):
    state = world.state
    return state.countdown_started_at, state.deadline, state.alerts_sent, state.last_proof_at


def reasons(world):
    return [event["reason"] for event in world.logged("email_rejected")]


def test_the_reply_shows_what_the_command_shows(armed):
    before = countdown(armed)
    request(armed)
    assert armed.check() == 0
    assert armed.titles() == [REPLY]
    assert countdown(armed) == before
    command = armed.run("status")[1].splitlines()
    reply = [line for line in armed.body().splitlines() if ": " in line or "switch is" in line]
    assert len(reply) >= 6
    assert set(reply) <= set(command)
    assert armed.logged("status_sent")
    assert not armed.logged("proof_accepted")
    state = armed.state
    assert state.pending_status_at is None
    assert state.last_status_reply_at == armed.clock.now
    assert [r.id for r in state.handled_requests] == ["id1"]


def test_the_alerts_are_unchanged(armed):
    armed.check(days=8)
    before = countdown(armed)
    assert before[2]
    request(armed)
    armed.check(minutes=5)
    assert countdown(armed) == before


def test_a_request_is_answered_once(armed):
    request(armed)
    for _ in range(5):
        armed.check(minutes=10)
    assert armed.titles() == [REPLY]


def test_a_request_seen_again_is_ignored(armed):
    """After a change of UIDVALIDITY, or a move to another folder."""
    request(armed)
    armed.check()
    armed.change_state(mailbox_positions={})
    armed.check(minutes=10)
    assert armed.titles() == [REPLY]
    assert reasons(armed) == ["already_counted"]


def test_a_request_already_answered_never_becomes_a_proof(due):
    due.clock.now -= timedelta(hours=1)
    due.change_state(last_check_at=due.clock.now)
    request(due)
    due.check()
    due.change_state(mailbox_positions={})
    due.check(hours=2)
    assert len(due.finals()) == 2


def test_old_identifiers_are_forgotten(armed):
    request(armed)
    armed.check()
    armed.check(days=4)
    assert len(armed.state.handled_requests) == 1  # the search can still find it
    armed.check(days=2)
    armed.check(minutes=5)
    assert armed.state.handled_requests == ()


def test_several_requests_receive_a_single_reply(armed):
    request(armed)
    armed.check()
    for _ in range(3):
        request(armed)
        armed.check(minutes=1)
    assert armed.titles() == [REPLY]
    armed.check(minutes=2)
    assert armed.titles() == [REPLY] * 2
    armed.check(minutes=30)
    assert len(armed.titles()) == 2


def test_a_custom_reply_interval(world):
    world.arm(status_request__minimum_reply_interval="1h")
    for _ in range(12):
        request(world)
        world.check(minutes=10)
    assert len(world.titles()) == 2


def test_a_failed_reply_is_retried_without_blocking_other_emails(armed):
    armed.clock.now = armed.state.deadline - 5 * DAY
    request(armed)
    failures = iter([True])

    def fail_once(to):
        armed.mail.errors = {"alex@example.org": "451 later"} if next(failures, False) else {}

    armed.mail.on_send = fail_once
    assert armed.check() == 1
    assert len(armed.titles()) == 1  # the alert
    state = armed.state
    assert state.retry_sending_at is None
    assert state.pending_status_at
    assert state.last_status_reply_at == armed.clock.now
    armed.check(minutes=4)
    assert len(armed.titles()) == 1
    armed.check(minutes=1)
    assert armed.titles()[-1] == REPLY
    assert armed.state.pending_status_at is None


def test_a_refused_login_starts_the_wait(armed):
    request(armed)
    armed.mail.refused_passwords.add(SECRET_3)
    assert armed.check() == 1
    assert armed.state.login_refusals == 1
    logins = armed.mail.logins
    armed.check(minutes=4)
    assert armed.mail.logins == logins
    armed.mail.refused_passwords.clear()
    armed.check(minutes=1)
    assert armed.titles() == [REPLY]
    assert armed.state.login_refusals == 0


def test_no_reply_while_sending_is_suspended(armed):
    request(armed)
    armed.change_state(retry_sending_at=armed.clock.now + timedelta(minutes=2))
    armed.check()
    assert armed.mail.sent == []
    armed.check(minutes=2)
    assert armed.titles() == [REPLY]


# --- After the deadline -------------------------------------------------------------------------


def test_a_request_after_the_deadline_counts_as_a_proof(due):
    request(due)
    due.check()
    assert due.finals() == []
    assert due.state.status == "armed"
    assert due.state.countdown_started_at == due.clock.now
    assert due.logged("proof_accepted")
    assert due.titles() == [CONFIRMATION, REPLY]
    assert "countdown has restarted" in due.body()
    assert "2027-01-29T13:00:00+01:00" in due.body()


@pytest.mark.parametrize("contacted", [True, False])
def test_a_request_during_delivery_cancels_and_disarms(due, contacted):
    due.mail.errors["kim@example.org"] = "451 later"
    if not contacted:
        due.mail.errors["sam@example.org"] = "451 later"
    due.check()
    assert due.state.status == "delivering"
    due.mail.errors.clear()
    due.mail.sent.clear()
    request(due)
    due.check(minutes=5)
    assert due.state.status == "disarmed"
    assert due.finals() == []
    assert due.titles() == [INTERRUPTION, REPLY]
    assert "remaining emails were cancelled" in due.body()
    assert "sam@example.org" not in due.body()


def test_a_request_after_the_delivery(due):
    due.check()
    due.mail.sent.clear()
    request(due)
    due.check(minutes=5)
    assert due.state.status == "delivered"
    assert due.titles() == [REPLY]
    assert "was sent to every recipient" in due.body()
    assert "counted" not in due.body()


# --- Other states -------------------------------------------------------------------------------


def test_a_request_while_disarmed(armed):
    armed.run("disarm")
    request(armed)
    armed.check()
    assert armed.state.status == "disarmed"
    assert armed.titles() == [REPLY]
    assert "The switch is disarmed" in armed.body()


def test_no_reply_while_failed(armed):
    armed.mailbox.refused_passwords.add("another-password")
    armed.deploy(service_account__password="another-password")
    armed.check()
    assert armed.state.status == "failed"
    armed.mail.sent.clear()
    request(armed)
    logins = armed.mailbox.logins
    armed.check(minutes=5)
    assert armed.mail.sent == []
    assert armed.mailbox.logins == logins


def test_no_reply_before_the_first_arming(world):
    world.deploy()
    world.check()
    world.mail.sent.clear()
    request(world)
    world.check(minutes=5)
    assert world.mail.sent == []


def test_a_request_received_before_arming_is_ignored(armed):
    request(armed, at=START - timedelta(hours=1))
    armed.check()
    assert armed.mail.sent == []
    assert reasons(armed) == ["before_arming"]


def test_a_rejected_configuration_is_mentioned(armed):
    armed.deploy(timing__countdown="0d")
    armed.check()
    request(armed)
    armed.check(minutes=5)
    assert "The latest configuration was rejected" in armed.body()


def test_arming_forgets_a_pending_request(armed):
    request(armed)
    armed.mail.errors["alex@example.org"] = "451 later"
    armed.check()
    armed.mail.errors.clear()
    armed.run("arm", answers=["y"])
    armed.check(minutes=10)
    assert armed.mail.sent == []


# --- With a real IMAP server --------------------------------------------------------------------


@pytest.fixture(scope="module")
def certificates():
    return Certificates()


@pytest.fixture
def server(armed, certificates):
    """The switch reads a local IMAP server instead of the in-memory mailbox."""
    server = ImapServer(certificates.server_context(), USER, SECRET_3).start()

    def mailbox(_):
        config = c.parse(
            toml(service_account__imap_host=HOST, service_account__imap_port=server.port)
        )
        return ImapMailbox(config, context=certificates.client_context(), timeout=2)

    object.__setattr__(armed.services, "mailbox", mailbox)
    armed.change_state(mailbox_positions={})
    yield server
    server.stop()


def raw(title="simple-dms status", sender="alex@example.org", body="blue horse", extra=""):
    return (
        f"From: {sender}\r\nSubject: {title}\r\n{extra}Message-ID: <{title}@x>\r\n\r\n{body}\r\n"
    ).encode()


@pytest.mark.parametrize(
    "title", ["simple-dms status", "SIMPLE-DMS STATUS", "Fwd: Simple-dms status"]
)
def test_the_title_ignores_case_and_prefixes(armed, server, title):
    server.deliver(raw(title), armed.clock.now)
    armed.check()
    assert armed.titles() == [REPLY]


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"body": "hello"}, "secret"),
        ({"sender": "eve@example.org"}, "sender"),
        ({"title": "status please"}, "title"),
        ({"extra": "Auto-Submitted: auto-replied\r\n"}, "automatic"),
    ],
)
def test_other_emails_get_no_reply(armed, server, changes, reason):
    server.deliver(raw(**changes), armed.clock.now)
    armed.check()
    assert armed.mail.sent == []
    assert reasons(armed) == [reason]


def test_the_reply_ignores_the_reply_address(armed, server):
    server.deliver(raw(extra="Reply-To: eve@example.org\r\nCc: eve@example.org\r\n"), START + DAY)
    armed.check()
    [(to, message)] = armed.mail.sent
    assert to == "alex@example.org"
    assert "eve" not in message.as_string()


def test_the_reply_is_not_itself_a_request(armed, server):
    server.deliver(raw(), armed.clock.now)
    armed.check()
    reply = armed.mail.sent[0][1].as_bytes()
    server.deliver(reply, armed.clock.now)
    armed.check(minutes=10)
    assert len(armed.mail.sent) == 1
