"""One check: read, decide, send, record. Order: data-model.md, "Decision for one check"."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

from simple_dms import engine, messages
from simple_dms.active import ActiveConfiguration, Loaded, Services, with_error
from simple_dms.config import Config, Timing
from simple_dms.events import EventLog
from simple_dms.i18n import N_
from simple_dms.mailbox import MailboxError, MailboxLoginRefused, Reading, Received
from simple_dms.sealed import SealedError, verify_checksum
from simple_dms.sender import Email, LoginRefused, Sender, SendError
from simple_dms.state import (
    Delivery,
    LockTimeout,
    State,
    StateError,
    StateMissing,
    StateStore,
    lock,
)

OK, FAILED, BAD_CONFIGURATION, BAD_STATE, LOCKED = 0, 1, 3, 4, 5
CLOCK_ERROR = N_("the clock is earlier than the last check")


class Checker:
    def __init__(
        self,
        services: Services,
        events: EventLog,
        stopping: Callable[[], bool] = lambda: False,
    ):
        self.services = services
        self.events = events
        self.stopping = stopping
        self.store = StateStore(services.state_dir)
        self.active = ActiveConfiguration(services, self.store, events)
        self.config: Config | None = None
        # Used only before the first arming, when no state can store them.
        self._retry_notification_at: datetime | None = None
        self._notification_refusals = 0

    @property
    def interval(self) -> timedelta:
        return (self.config.timing if self.config else Timing()).check_interval

    def run(self) -> int:
        """Returns an exit code of contracts/cli.md. Unexpected errors are not caught."""
        self.events.record("check_started")
        try:
            with lock(self.services.state_dir):
                code = self._check()
        except LockTimeout:
            self.events.record("state_error", error="another command is still running")
            return LOCKED
        except OSError as error:
            self.events.record("state_error", error=f"storage failure: {error.strerror}")
            return FAILED
        self.events.record("check_finished")
        return code

    def _check(self) -> int:
        now = self.services.clock()
        state: State | None = None
        problem: str | None = None
        readable = True
        try:
            state = self.store.load()
        except StateMissing:
            problem = "no state is stored: the switch has never been armed, or its state was lost"
        except StateError as error:
            problem, readable = str(error), False
        if state is not None and engine.clock_is_behind(state, now):
            self.events.record("clock_error", error=CLOCK_ERROR)
            if state.status != "failed" and "clock" not in state.last_errors:
                self.store.save(with_error(state, "clock", CLOCK_ERROR, now))
            return BAD_STATE
        if state is not None and state.status == "failed" and self.active.unchanged(state):
            return BAD_CONFIGURATION

        state, loaded = self.active.update(state, readable, now)
        if loaded is not None:
            self.config = loaded.config
        if problem is not None:
            self.events.record("state_error", error=problem)
            if loaded is None:
                return BAD_CONFIGURATION if readable else BAD_STATE
            if readable:
                self._notify_before_arming(loaded, now)
            return BAD_STATE
        if state is None or state.status == "failed":
            return BAD_CONFIGURATION
        if loaded is None:
            self.store.save(replace(state, last_check_at=now))
            return BAD_CONFIGURATION
        return _Check(self, with_error(state, "clock", None, now), loaded, now).run()

    def _notify_before_arming(self, loaded: Loaded, now: datetime) -> None:
        if self._retry_notification_at is not None and now < self._retry_notification_at:
            return
        email = self.active.notification(None, loaded)
        if email is None:
            return
        try:
            transport = self.services.transport(loaded.config.account)
            Sender(loaded.config, transport, self.events).send(email)
        except SendError as error:
            wait = loaded.config.timing.retry_interval
            if isinstance(error, LoginRefused):
                self._notification_refusals += 1
                wait = engine.login_wait(loaded.config.timing, self._notification_refusals)
            self._retry_notification_at = now + wait
        else:
            self.active.notified()


class _Check:
    """The steps that need a state and a valid configuration."""

    def __init__(self, checker: Checker, state: State, loaded: Loaded, now: datetime):
        self.checker = checker
        self.services = checker.services
        self.events = checker.events
        self.active = checker.active
        self.store = checker.store
        self.state = state
        self.loaded = loaded
        self.config = loaded.config
        self.timing = loaded.config.timing
        self.now = now
        self.code = OK
        self.refused: set[str] = set()  # kinds of login refused in this check
        retry_at = state.retry_login_at
        self.waiting = retry_at is not None and now < retry_at  # no login in this check
        transport = self.services.transport(self.config.account)
        self.sender = Sender(self.config, transport, self.events)

    def run(self) -> int:
        mailbox_read = self._read_mailbox()
        self._send_pending()
        self._send_alert()
        if self._can_send() and self._final_allowed(mailbox_read):
            self._deliver()
        self._save(last_check_at=self.now)
        return self.code

    def _save(self, **changes: object) -> None:
        self.state = replace(self.state, **changes)  # type: ignore[arg-type]
        self.store.save(self.state)

    # Reading

    def _read_mailbox(self) -> bool:
        state = self.state
        if self.waiting:
            return False
        if state.retry_mailbox_at is not None and self.now < state.retry_mailbox_at:
            return False
        since = self.now - self.timing.mailbox_search_period
        if state.last_mailbox_success_at is not None:
            since = min(since, state.last_mailbox_success_at)
        try:
            mailbox = self.services.mailbox(self.config)
            reading = mailbox.read(state.mailbox_positions, since, self.now)
        except MailboxError as error:
            self.events.record("mailbox_failed", error=str(error))
            self.code = FAILED
            self.state = with_error(state, "mailbox", str(error), self.now)
            if isinstance(error, MailboxLoginRefused):
                self.events.record("login_refused", error=str(error))
                self._login_refused("reading")
            else:
                if error.logged_in:
                    self.state = engine.login_accepted(self.state, "reading")
                self._save(retry_mailbox_at=self.now + self.timing.retry_interval)
            self._send_warning(str(error))
            return False
        self.state = engine.login_accepted(state, "reading")
        self._apply(reading)
        return True

    def _login_refused(self, kind: str) -> None:
        """Saved at once, so that an interruption does not shorten the wait."""
        first = not self.refused
        self.refused.add(kind)
        self.state = engine.login_refused(self.state, self.timing, self.now, kind, first=first)
        self._save()

    def _apply(self, reading: Reading) -> None:
        """Record everything found in a single write."""
        for rejection in reading.rejections:
            self._reject(rejection.folder, rejection.uid, rejection.reason)
        proofs = [email for email in reading.received if self._is_new_proof(email)]
        self.state = replace(
            with_error(self.state, "mailbox", None, self.now),
            mailbox_positions=reading.positions,
            last_mailbox_success_at=self.now,
            retry_mailbox_at=None,
        )
        if proofs:
            self._accept_proof(max(email.received_at for email in proofs))
        self._save()

    def _reject(self, folder: str, uid: int, reason: str) -> None:
        self.events.record("email_rejected", folder=folder, uid=uid, reason=reason)

    def _is_new_proof(self, email: Received) -> bool:
        state = self.state
        overdue = state.deadline is not None and self.now >= state.deadline
        reason = None
        if state.status not in ("armed", "delivering") or state.armed_at is None:
            reason = "not_armed"
        # Mail servers give the reception time to the second.
        elif email.received_at < state.armed_at.replace(microsecond=0):
            reason = "before_arming"
        elif state.last_proof_at is not None and email.received_at <= state.last_proof_at:
            reason = "already_counted"
        elif email.purpose == "status" and not overdue:
            reason = "unsupported"  # status requests are not answered yet
        if reason is not None:
            self._reject(email.folder, email.uid, reason)
            return False
        self.events.record("proof_accepted", folder=email.folder, uid=email.uid)
        return True

    def _accept_proof(self, received_at: datetime) -> None:
        state = replace(self.state, last_proof_at=received_at)
        if state.status == "delivering":
            self.events.record("final_cancelled", reason="proof_of_life")
            state = replace(
                state,
                status="disarmed",
                status_reason=N_("a proof of life interrupted the final delivery"),
                pending_confirmation_at=None,
                pending_interruption_at=self.now,
            )
        else:
            if state.countdown_started_at is None or received_at > state.countdown_started_at:
                state = engine.restart(state, self.timing, received_at)
            state = replace(state, pending_confirmation_at=received_at)
        self.state = state

    # Sending

    def _can_send(self) -> bool:
        if self.waiting or "sending" in self.refused:
            return False
        retry_at = self.state.retry_sending_at
        return retry_at is None or self.now >= retry_at

    def _send(self, email: Email) -> bool:
        """After a failure, nothing more is sent before the retry interval."""
        try:
            self.sender.send(email)
        except SendError as error:
            self._sending_failed(error)
            return False
        self.state = engine.login_accepted(self.state, "sending")
        self.state = with_error(self.state, "sending", None, self.now)
        self.state = replace(self.state, retry_sending_at=None)
        return True

    def _sending_failed(self, error: SendError) -> None:
        self.code = FAILED
        self.state = with_error(self.state, "sending", str(error), self.now)
        if isinstance(error, LoginRefused):
            self._login_refused("sending")
            return
        if error.logged_in:
            self.state = engine.login_accepted(self.state, "sending")
        retry_at = self.now + self.timing.retry_interval
        self.state = replace(self.state, retry_sending_at=retry_at)

    def _send_warning(self, error: str) -> None:
        if not engine.warning_due(self.state, self.timing, self.now) or not self._can_send():
            return
        retry_at = self.state.retry_login_at if "reading" in self.refused else None
        if self._send(messages.warning(self.config, error, self.now, retry_at)):
            self._save(last_mailbox_warning_at=self.now)

    def _send_pending(self) -> None:
        state = self.state
        if state.pending_confirmation_at is not None and self._can_send():
            email = messages.confirmation(self.config, state, state.pending_confirmation_at)
            if self._send(email):
                self._save(pending_confirmation_at=None)
        if state.pending_interruption_at is not None and self._can_send():
            email = messages.interruption(self.config, state)
            if self._send(email):
                self._save(pending_interruption_at=None)
        if self._can_send():
            email = self.active.notification(self.state, self.loaded)
            if email is not None and self._send(email):
                self.active.notified()

    def _send_alert(self) -> None:
        due = engine.due_alerts(self.state, self.timing, self.now)
        if due and self._can_send():
            email = messages.alert(self.config, self.state, self.now)
            if self._send(email):
                self._save(
                    alerts_sent=self.state.alerts_sent + due,
                    first_alert_at=self.state.first_alert_at or self.services.clock(),
                )

    # Final delivery

    def _final_allowed(self, mailbox_read: bool) -> bool:
        def allowed(sealed_ok: bool) -> bool:
            return engine.final_allowed(
                self.state, self.timing, self.now, mailbox_read=mailbox_read, sealed_ok=sealed_ok
            )

        if not allowed(sealed_ok=True):
            return False
        try:
            verify_checksum(self.loaded.pdf, self.loaded.check)
        except SealedError as error:
            self.events.record("config_error", error=str(error))
            self.state = with_error(self.state, "config", str(error), self.now)
            self.code = BAD_CONFIGURATION
            return allowed(sealed_ok=False)
        return True

    def _deliver(self) -> None:
        known = {delivery.address.lower(): delivery for delivery in self.state.deliveries}
        if self.state.status == "armed":
            known = {}
            self.events.record("final_started", deadline=self.state.deadline)
        recipients = {recipient.address.lower(): recipient for recipient in self.config.recipients}
        # A removed recipient is no longer contacted; those already sent are kept.
        deliveries = [d for a, d in known.items() if a in recipients or d.status == "sent"]
        deliveries += [Delivery(r.address) for a, r in recipients.items() if a not in known]
        self._save(
            status="delivering",
            status_reason=N_("the deadline has passed"),
            pending_confirmation_at=None,
            deliveries=tuple(deliveries),
        )
        failure: SendError | None = None
        for index, delivery in enumerate(deliveries):
            if delivery.status == "sent":
                continue
            if self.checker.stopping():
                break
            attempt = replace(delivery, status="sending", attempts=delivery.attempts + 1)
            self._save_delivery(index, attempt)
            email = messages.final(
                self.config, recipients[delivery.address.lower()], self.loaded.pdf
            )
            try:
                self.sender.send(email, attempt=attempt.attempts)
            except SendError as error:
                failure = error
                retried = replace(attempt, status="pending", last_error=str(error))
                self._save_delivery(index, retried)
                if isinstance(error, LoginRefused):
                    break
            else:
                self.state = engine.login_accepted(self.state, "sending")
                accepted_at = self.services.clock()
                self._save_delivery(
                    index, replace(attempt, status="sent", sent_at=accepted_at, last_error=None)
                )
        if failure is not None:
            self._sending_failed(failure)
        elif all(delivery.status == "sent" for delivery in self.state.deliveries):
            self.state = with_error(self.state, "sending", None, self.now)
            self._save(
                status="delivered",
                status_reason=N_("the final email was sent to every recipient"),
                retry_sending_at=None,
            )

    def _save_delivery(self, index: int, delivery: Delivery) -> None:
        deliveries = list(self.state.deliveries)
        deliveries[index] = delivery
        self._save(deliveries=tuple(deliveries))
