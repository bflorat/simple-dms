---

description: "Task list for the Email Dead Man's Switch"
---

# Tasks: Email Dead Man's Switch

> **SECRET_1**: proof-of-life secret. **SECRET_2**: PDF passphrase. **SECRET_3**: service account password. **K8S_1**: Kubernetes Secret supplied by the user. **K8S_2**: last valid copy of K8S_1, saved by the tool. Details in [spec.md](./spec.md#names-of-the-secrets).

**Input**: Design documents from `/specs/001-email-dead-man-switch/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: Required. Constitution Principle III imposes strict TDD: each test task is written first
and must be seen to fail for the expected reason before its implementation starts.

**Organization**: Tasks are grouped by user story. Story numbers follow spec.md; phases follow
priority, so US7 and US8 (P2) come before US5 and US6 (P3).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependency on an incomplete task)
- **[Story]**: User story the task belongs to
- Paths are relative to the repository root. Design documents are in
  `specs/001-email-dead-man-switch/`.
- In every task, all user-visible text goes through `gettext`, and the current time comes from an
  injected clock.

---

## Phase 1: Setup

**Purpose**: Project initialization

- [X] T001 Create `pyproject.toml` (Python 3.12+, `simple-dms` entry point, runtime dependencies `fpdf2` and `cryptography` only, development dependencies from plan.md plus `ruff`), the `src/simple_dms/` package and the `tests/unit/`, `tests/integration/`, `tests/contract/` directories, then generate `uv.lock`
- [X] T002 [P] Create `.gitignore` covering Python artifacts, `config.toml`, `final.pdf` and `final.check`

- [X] T003 [P] Configure `ruff`, `pytest` and `pytest-cov` in `pyproject.toml`, with branch coverage and a 98% minimum, add `tests/check_coverage.py` to require 100% for `engine.py`, `proof.py`, `sealed.py`, `active.py`, `sender.py`, `check.py`, `state.py`, `config.py`, `kube.py`, `mailbox.py`, `rehearsal.py`, `cli.py` and `events.py`, once they exist, making tests fail on any non-local network connection through `tests/conftest.py`
- [X] T004 [P] Add a Noto Sans font covering Latin, Greek and Cyrillic, with its license, in `src/simple_dms/fonts/`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Components used by every story

**⚠️ CRITICAL**: No user story work can begin until this phase is complete

### Tests

- [X] T005 [P] Create the controllable clock and in-memory fake mailbox and sender in `tests/fakes.py`
- [X] T006 [P] Write tests for every rule, default and error message in contracts/configuration.md, including no recipients, secrets made of digits or present in the tool's texts, unknown keys, line breaks and control characters in settings, file permissions, and a `passphrase` setting, in `tests/contract/test_configuration.py`
- [X] T007 [P] Write tests for state validation, atomic writes, interruption at each write step, missing or corrupt files and lock timeout in `tests/unit/test_state.py`
- [X] T008 [P] Write tests for event format, information events on stdout, error events on stderr, file output, omission of routine and repeated events from the file, redaction, a result for every type of email, and neutralized line breaks and terminal control codes in `tests/unit/test_events.py`
- [X] T009 [P] Write tests for language selection, system-language use before configuration and English fallback in `tests/unit/test_i18n.py`
- [X] T010 [P] Write tests for TLS, STARTTLS, certificate rejection, timeouts, authentication failure, refused line breaks in headers, hostile server error texts, one addressee per email and blocking of texts containing SECRET_1, SECRET_3 or, when known, SECRET_2 in `tests/integration/test_sender.py`, using a local `aiosmtpd` server with `trustme` certificates

### Implementation

- [X] T011 [P] Implement configuration loading and validation in `src/simple_dms/config.py`
- [X] T012 [P] Implement the state, its lock and atomic writes in `src/simple_dms/state.py`, enforcing the constraints of data-model.md `State.version`, `State.status`, `State.armed_at`, `State.config_digest`, `State.countdown_started_at`, `State.deadline`, `State.last_errors`, `State.status_reason`, `State.last_proof_at`, `State.last_check_at`, `State.last_mailbox_success_at`, `State.retry_mailbox_at`, `State.retry_sending_at`, `State.login_refusals`, `State.refused_logins`, `State.retry_login_at`, `State.pending_interruption_at`, `State.mailbox_positions`, `State.handled_requests`, `State.pending_confirmation_at`, `State.pending_status_at`, `State.last_status_reply_at`, `State.deliveries`, `Delivery.address`, `Delivery.status`, `Delivery.attempts`, `Delivery.sent_at` and `Delivery.last_error`
- [X] T013 [P] Implement the event log in `src/simple_dms/events.py`, following data-model.md `Event.time`, `Event.level`, `Event.event`, `Event.email_role`, `Event.email_type`, `Event.recipient`, `Event.attempt`, `Event.error`, `Event.reason`, `Event.folder`, `Event.uid` and `Event.deadline`
- [X] T014 [P] Implement language selection and time display (ISO 8601 with offset, configured time zone) in `src/simple_dms/i18n.py`
- [X] T015 Implement SMTP sending with the check for SECRET_1, SECRET_3 and, when known, SECRET_2 in `src/simple_dms/sender.py` (depends on T011, T013)
- [X] T016 Implement the command-line skeleton in `src/simple_dms/cli.py`: subcommand dispatch, exit codes from contracts/cli.md, errors on stderr, `--help` and `--version`

**Checkpoint**: Foundation ready

---

## Phase 3: User Story 1 - Deliver the final message (Priority: P1) 🎯 MVP, part 1

**Goal**: An armed switch delivers the encrypted message to every recipient after the deadline.

**Independent Test**: Arm with test addresses and a fake mailbox containing no proof of life, advance
the clock past the deadline, then open the received PDF with SECRET_2.

> This phase includes the minimum version of alerts, because FR-012 forbids a final email without
> prior notice.

### Tests for User Story 1

- [X] T017 [P] [US1] Write tests for PDF encryption, wrong SECRET_2, exact text recovery with `pypdf`, refused characters, extra fonts, a damaged PDF detected without SECRET_2, and every `final.check` mismatch in `tests/unit/test_sealed.py`
- [X] T018 [P] [US1] Write tests for every final-send condition in data-model.md "Decision for one check", alone and combined, including the minimum notice and a clock error that lasts over several checks, in `tests/unit/test_engine_final.py`
- [X] T019 [P] [US1] Write tests for the alert and final emails against contracts/emails.md, including a configured title with accents, the translated default, and a recipient's note shown only to them, in `tests/contract/test_emails_final.py`
- [X] T020 [P] [US1] Write tests for `init`, `seal`, `arm`, `check` and `run`, including the hidden prompt for SECRET_2, two different values, refusal without a terminal or in a pod, its absence from files and output, every rule on SECRET_2 when sealing, including each complexity rule of FR-056 alone and combined, a PDF that is too large, every `arm` refusal except unreadable folders (T032), `arm` ending a clock error after confirmation or refusing without it, exit codes, and its late-alert warning, in `tests/contract/test_cli_delivery.py`
- [X] T021 [P] [US1] Write tests for full delivery, partial failure and retry, interruption before and after each send, mismatch at delivery, recipients added or removed during delivery, silence after delivery, delivery within two check intervals (SC-002) and a normal check within 30 seconds in `tests/integration/test_delivery.py`
- [X] T022 [P] [US1] Write tests for the check interval, recovery from expected errors, exit on unexpected ones and termination during a send in `tests/unit/test_loop.py`

### Implementation for User Story 1

- [X] T023 [P] [US1] Implement PDF creation, character checks and the verification file (research.md R1 and R9), following data-model.md `final.check` fields `version`, `pdf_sha256`, `salt`, `scrypt_n`, `scrypt_r`, `scrypt_p` and `pdf_hmac`, in `src/simple_dms/sealed.py`
- [X] T024 [P] [US1] Implement the deadline, due-alert and final-send decisions as pure functions in `src/simple_dms/engine.py`
- [X] T025 [P] [US1] Implement the alert and final emails in `src/simple_dms/messages.py`
- [X] T026 [US1] Implement one check in `src/simple_dms/check.py`: lock, clock check, alert, per-recipient delivery and retry interval, saving data-model.md `Delivery.status`, `Delivery.attempts`, `Delivery.sent_at` and `Delivery.last_error` before and after each send, applying `State.retry_sending_at`, `State.alerts_sent` and `State.first_alert_at` as defined in data-model.md, with the mailbox passed in as an interface (depends on T023, T024, T025)
- [X] T027 [US1] Implement the loop and termination handling in `src/simple_dms/loop.py` (depends on T026)
- [X] T028 [US1] Add `init`, `seal`, `arm`, `check` and `run` to `src/simple_dms/cli.py` (depends on T027)

**Checkpoint**: Delivery works with a fake mailbox. **Do not arm a real switch yet**: proofs of life
are not read until US2 is complete.

---

## Phase 4: User Story 2 - Prove being alive by email (Priority: P1) 🎯 MVP, part 2

**Goal**: An email containing SECRET_1 restarts the countdown.

**Independent Test**: Put valid and invalid emails in a scripted mailbox, run a check for each, and
verify that only valid ones move the deadline.

### Tests for User Story 2

- [X] T029 [P] [US2] Write tests for sender matching, titles (both words required, whole words, any order and case, replies to alerts in every language, status title), SECRET_1 recognition in text, HTML, wrapped and differently encoded bodies, several `From` addresses, bounces, each automatic-reply header, and every threat in the "Untrusted content" table of research.md R4 in `tests/unit/test_proof.py`, with sample emails in `tests/fixtures/emails/`
- [X] T030 [P] [US2] Create a scripted IMAP server over TLS in `tests/integration/imap_server.py`, and `tests/integration/run_mail_servers.py`, which runs it with a local `aiosmtpd` server for T044
- [X] T031 [US2] Write tests for read-only access, junk-folder detection, the 2-day search and its extension after a longer interruption, positions and `UIDVALIDITY` changes, header-only downloads and logged reason when the sender or title does not match, `INTERNALDATE` handling, emails at, below and above the maximum size and never downloaded above it, a wrongly announced size, the header limit, many emails handled one at a time, a hostile email followed by a valid proof of life, commands free of email content, timeouts, bad certificates and connection loss at each command in `tests/integration/test_mailbox.py` (depends on T030)
- [X] T032 [P] [US2] Write tests for a proof of life sent before any alert, as a new email and as a reply, several in a row, the confirmation email and its failure and retry, repeated emails, emails received before arming, future reception times, proof after the deadline, during partial delivery (including a "Delivery interrupted" email that fails, then is retried while disarmed) and after delivery, and `arm` refused when a folder cannot be read, in `tests/integration/test_proof_of_life.py`

### Implementation for User Story 2

- [X] T033 [P] [US2] Implement proof-of-life validation (research.md R4) in `src/simple_dms/proof.py`
- [X] T034 [P] [US2] Implement IMAP reading (research.md R4) in `src/simple_dms/mailbox.py`, following data-model.md `State.mailbox_positions`
- [X] T035 [US2] Add countdown restart to `src/simple_dms/engine.py`, respecting data-model.md `State.countdown_started_at` and `State.deadline`, and the "Proof-of-life confirmation" and "Delivery interrupted" emails to `src/simple_dms/messages.py`, with tests of their content in `tests/contract/test_emails_proof.py` written first
- [X] T036 [US2] Connect mailbox reading to `src/simple_dms/check.py`, send the confirmation following data-model.md `State.pending_confirmation_at`, updating data-model.md `State.last_proof_at`, `State.last_mailbox_success_at` and `State.mailbox_positions` in one write, cancel remaining sends when needed following data-model.md `State.pending_interruption_at`, and make `arm` in `src/simple_dms/cli.py` test every folder (depends on T033, T034, T035)

### Configuration changes and minimum control

> `status` and `disarm` belong to US5 but are needed before a real switch is armed (Constitution
> Principle IV).

- [X] T037 [P] [US5] Write tests for valid, invalid and unreadable changes, removal of all recipients in each state and after `disarm`, missing or damaged PDF, a `passphrase` setting, a login refused for reading or sending (status `failed`, one warning attempt), the same refusal before the first arming (no state, no later login), no usable files in K8S_1 or K8S_2 (status `failed` only if a later check, at least 2 minutes after the first, finds none either, no email), a change deployed while the clock is behind (applied only once the clock is right, with a full countdown), a `failed` switch from each previous status (no login or write, even after a restart, return with other valid files, the previous files or `arm`, full countdown restart if it was armed, `disarm`, a server that cannot be reached, a second refused login without a new email, files without recipients refused if it was armed or delivering), temporary network failure, interruption at each step, restart after a rejected change, immediate effect of each setting, countdown restart after a change to any setting, longer and shorter durations while armed, a change after the deadline (new alert and full notice required), no restart after an invalid change or identical files, a change during delivery, single notification, unavailable or refusing Kubernetes API, digest mismatch and absence of SECRET_1, SECRET_2 and SECRET_3 on the volume in `tests/integration/test_active_config.py`
- [X] T038 [P] [US5] Write tests for `status` in each state, before the first arming and without recipients, its unchanged countdown, every item of the status reply in contracts/emails.md, its stable JSON keys, rejected configuration, no readable configuration, exit codes and errors, and for `disarm` in each state, in `tests/contract/test_cli_status.py`
- [X] T039 [US5] Add the "Configuration applied" and "Configuration error" emails to `src/simple_dms/messages.py`, with tests in `tests/contract/test_emails_config.py` written first
- [X] T040 [US5] Implement the active configuration (research.md R10) in `src/simple_dms/active.py` and the update of K8S_2 in `src/simple_dms/kube.py`, tested against a local HTTPS server in `tests/integration/test_kube.py` written first, restarting the countdown after any valid change through data-model.md `State.config_digest`, `State.countdown_started_at` and `State.deadline`, following data-model.md `active.json` fields `active_digest`, `rejected_digest` and `notified_digest`, and data-model.md `State.status_before_failure` and `State.failed_files_digest` for a failed switch, and use it in `src/simple_dms/check.py` and `src/simple_dms/cli.py` (depends on T036, T039)
- [X] T041 [US5] Implement `status`, with every JSON key of contracts/cli.md (`login_refusals` is 0 and `retry_login_at` null until T051), and `disarm`, which clears data-model.md `active.json` field `rejected_digest`, in `src/simple_dms/cli.py` (depends on T040)

### Packaging

- [X] T042 [P] [US2] Create `Containerfile`: locked dependencies, time zone data, non-root user, read-only root filesystem support, entry point `simple-dms`, default command `run`
- [X] T043 [P] [US2] Create the Deployment, PersistentVolumeClaim, K8S_2 without data, and service account limited to K8S_2, with the settings and readiness probe of research.md R2 and R10, in `deploy/base/`, and the example with `secretGenerator` and its name hash, listing only `config.toml`, `final.pdf` and `final.check`, so that a change to K8S_1 restarts the pod, in `deploy/overlays/example/`
- [X] T044 [US2] Validate the manifests with `kubectl kustomize` on a temporary copy of `deploy/overlays/example` containing test versions of `config.toml`, `final.pdf` and `final.check`, then in a local cluster validate the image, `arm`, `status`, `disarm`, a valid and an invalid change to K8S_1, and the preservation of K8S_2 when the overlay is applied again. Use local test mail servers started by `tests/integration/run_mail_servers.py` (the IMAP server of T030 and `aiosmtpd`), whose certificate the temporary overlay trusts through `SSL_CERT_FILE`, so that no real mailbox is needed. If no container tool or local cluster is available, report it and leave this task open (depends on T041, T042, T043)
- [X] T045 [US2] Write installation, configuration, arming, `status`, `disarm`, where to run each command, checking `status` after a change of password because a refused login makes the switch `failed`, configuration-change (including that every change postpones the final email, and how to delete the previous version of K8S_1 once the change is confirmed, without deleting the one in use or K8S_2), and instructions for protecting K8S_1, K8S_2 and SECRET_2, which must never be deployed, in `README.md`

**Checkpoint**: MVP. The switch can be tried in English with test messages. Do not entrust it with a
real message before T051, which adds the longer waits after refused logins.

---

## Phase 5: User Story 3 - Be alerted before the deadline (Priority: P2)

**Goal**: Each scheduled alert is sent once, and missed ones are combined.

**Independent Test**: Advance the clock through the schedule and check the alerts received.

- [X] T046 [P] [US3] Write tests for the whole schedule, custom schedules, alerts combined after downtime, downtime beyond the deadline, cancellation by a proof of life and failed alerts in `tests/unit/test_engine_alerts.py`
- [X] T047 [P] [US3] Write a one-year simulation with random proofs of life, outages and restarts in `tests/integration/test_simulated_year.py`, verifying SC-001 and SC-003
- [X] T048 [US3] Complete alert scheduling and combination in `src/simple_dms/engine.py` and `src/simple_dms/check.py`, following data-model.md `State.alerts_sent` and `State.first_alert_at`

**Checkpoint**: Forgetting a proof of life produces a reliable series of alerts

---

## Phase 6: User Story 4 - Handle an unreadable mailbox safely (Priority: P2)

**Goal**: An unreadable mailbox holds the final email and warns the monitored person.

**Independent Test**: Make the mailbox fail past the deadline, then restore it.

- [X] T049 [P] [US4] Write tests for login, network, certificate and folder failures, the retry interval, the doubling wait after refused logins and its maximum, for reading, sending and both, no login during the wait even after a restart, its end after a successful login, `arm` or a valid configuration change, the same waits without a warning while disarmed or delivered, one warning per warning interval, a failing warning, the held final email, recovery, and the display of refusals and the next attempt by `status` and its JSON keys, in `tests/integration/test_mailbox_failure.py`
- [X] T050 [US4] Add the mailbox warning to `src/simple_dms/messages.py`, with a redacted error, and tests of its content in `tests/contract/test_emails_warning.py` written first
- [X] T051 [US4] Implement mailbox retries, warnings and unresolved errors in `src/simple_dms/check.py`, following data-model.md "Waiting after a failure", `State.retry_mailbox_at`, `State.login_refusals`, `State.refused_logins`, `State.retry_login_at` and `State.last_mailbox_warning_at`, and show refused logins in `status` in `src/simple_dms/cli.py` (depends on T050)

**Checkpoint**: A technical failure can no longer cause an unwarranted final email

---

## Phase 7: User Story 7 - Check that recipients can open the message (Priority: P2)

**Goal**: The user tests every recipient, or one, from the command line.

**Independent Test**: Run `rehearse`, open each `test.pdf`, and check that each contains the
code displayed.

### Tests for User Story 7

- [X] T052 [P] [US7] Write tests for code format, the same code for all recipients, a new code for each run, SECRET_2 mismatch, failure for one recipient, and absence of the code from emails to recipients and from logs in `tests/unit/test_rehearsal.py`
- [X] T053 [P] [US7] Write tests for the rehearsal email, including `Reply-To`, the test marker and each recipient's own note, in `tests/contract/test_emails_rehearsal.py`
- [X] T054 [P] [US7] Write tests for `rehearse` with and without `--recipient`, their confirmation and its refusal, the hidden prompt for SECRET_2, a wrong value, refusal without a terminal or in a pod, displayed code and result for each recipient, exit codes, unchanged state and refusal without recipients in `tests/contract/test_cli_rehearsal.py`

### Implementation for User Story 7

- [X] T055 [P] [US7] Add the rehearsal email to `src/simple_dms/messages.py`
- [X] T056 [US7] Implement the recipient rehearsal in `src/simple_dms/rehearsal.py`, reusing `src/simple_dms/sealed.py` (depends on T055)
- [X] T057 [US7] Add `rehearse` and its `--recipient` option to `src/simple_dms/cli.py` and document it, including that it runs on the user's computer and asks for SECRET_2, in `README.md` (depends on T056)

**Checkpoint**: Recipients can be tested at any time

---

## Phase 8: User Story 8 - Ask for the status by email (Priority: P2)

**Goal**: The monitored person receives the countdown by email on request.

**Independent Test**: Send a request, compare the reply with `simple-dms status`, and verify that the
deadline has not moved.

- [X] T058 [P] [US8] Write tests for the status reply in each state except `failed` against contracts/emails.md, including the absence of recipients' addresses, in `tests/contract/test_emails_status.py`
- [X] T059 [P] [US8] Write tests for exact title matching in uppercase, lowercase and mixed case, unchanged countdown, missing SECRET_1 and another sender (no reply, rejection logged), a request after the deadline and during delivery counting as a proof of life, a different `Reply-To`, automatic emails, repeated checks, the minimum reply interval, a failed reply, and requests while disarmed, delivering or delivered, and no reply while `failed`, in `tests/integration/test_status_request.py`
- [X] T060 [US8] Add the status reply to `src/simple_dms/messages.py`, sharing its data with the `status` command of `src/simple_dms/cli.py`
- [X] T061 [US8] Detect and answer requests in `src/simple_dms/check.py`, following data-model.md `State.handled_requests`, `State.pending_status_at` and `State.last_status_reply_at`, and document them in `README.md` (depends on T060)

**Checkpoint**: The countdown can be checked from any device

---

## Phase 9: User Story 5 - Verify and control the switch (Priority: P3), remaining part

**Goal**: The user can review every email without contacting recipients. The rest of US5 is in Phase 4.

**Independent Test**: Run each form of `dry-run` on a test switch and verify that no recipient is contacted.

- [X] T062 [P] [US5] Write tests for `dry-run` and `dry-run --send`, including the absence of contact with recipients, an unchanged state, a configuration without recipients, and an error message instead of dates when the switch has never been armed, is disarmed, or has no state on the user's computer, in `tests/contract/test_cli_control.py`
- [X] T063 [US5] Implement `dry-run` and `dry-run --send` in `src/simple_dms/cli.py`, and document them in `README.md`

**Checkpoint**: All functions are available in English

---

## Phase 10: User Story 6 - Use the tool in one's own language (Priority: P3)

**Goal**: All text is available in the 18 supported languages.

**Independent Test**: Generate every output and email in each language and look for missing text.

- [X] T064 [P] [US6] Write tests for complete catalogs, matching placeholders, up-to-date `.mo` files, every email and command in every language, and an unchanged final message in `tests/contract/test_translations.py`
- [X] T065 [US6] Extract all text to `src/simple_dms/locales/simple_dms.pot` and create the 17 non-English catalogs under `src/simple_dms/locales/` (depends on all previous stories)
- [X] T066 [P] [US6] Translate French, Spanish, German, Italian, Portuguese and Dutch in `src/simple_dms/locales/{fr,es,de,it,pt,nl}/LC_MESSAGES/simple_dms.po`
- [X] T067 [P] [US6] Translate Polish, Czech, Romanian, Swedish, Danish and Greek in `src/simple_dms/locales/{pl,cs,ro,sv,da,el}/LC_MESSAGES/simple_dms.po`
- [X] T068 [P] [US6] Translate Ukrainian, Turkish, Simplified Chinese, Japanese and Korean in `src/simple_dms/locales/{uk,tr,zh_CN,ja,ko}/LC_MESSAGES/simple_dms.po`
- [X] T069 [US6] Compile the catalogs and use English in the PDF explanation when no suitable font is available, in `src/simple_dms/rehearsal.py` (depends on T066, T067, T068)
- [ ] T070 [US6] **Human task**: have a fluent speaker review the decryption instructions in each language, and record the reviews in `src/simple_dms/locales/REVIEWS.md`

**Checkpoint**: All stories complete

---

## Phase 11: Polish & Cross-Cutting Concerns

- [X] T071 [P] Write a leak test that runs every scenario and searches all files, logs, outputs and emails for SECRET_1, SECRET_2, SECRET_3 and plaintext in `tests/integration/test_leaks.py`, verifying SC-006, and fix any leak found
- [X] T072 [P] Document backups, monitoring of the pod, time synchronization, mail-provider requirements, including an app password that does not expire and the check interval, and upgrades in `README.md`, after rechecking current provider rules
- [X] T073 Recheck that every dependency in `uv.lock` is needed, maintained and free of applicable advisories, including `CVE-2026-137940` in `pillow`, and update `specs/001-email-dead-man-switch/plan.md`
- [X] T074 Close every remaining coverage gap or justify it next to the code in `src/simple_dms/`, then review the code against every principle in `.specify/memory/constitution.md` and correct any deviation
- [X] T075 **Human task**: complete the real-mail validation in `specs/001-email-dead-man-switch/quickstart.md` with addresses you own, including opening `message.pdf` on a computer and a phone, and time the setup from `init` to `arm` with an existing service account to verify SC-005 (under 15 minutes)
- [ ] T076 **Human task**: have ten non-technical testers open a final message, and record the results for SC-004 in `specs/001-email-dead-man-switch/quickstart.md`
- [X] T077 Fix the two problems found by T075: warn in `arm` and `status` when no junk folder is recognized (FR-062), and replace the previous configuration error when the switch fails, in `src/simple_dms/{mailbox,cli,active}.py`, with tests, translations and documentation

---

## Dependencies & Execution Order

```text
Setup → Foundational → US1 → US2 (MVP) ─┬→ US3 ─┐
                                        ├→ US4 ─┼→ US6 → Polish
                                        ├→ US7 ─┤
                                        ├→ US8 ─┤
                                        └→ US5 ─┘
```

- **US2 depends on US1**: it restarts the countdown that US1 creates.
- **US3, US4, US7, US8 and US5** depend only on the MVP. They can be done in any order, but several change
  `check.py`, `messages.py` or `cli.py`, so parallel work on them requires merging.
- **US6 comes last**, so that text is translated only once.

### Within Each User Story

- Tests are written first and must fail for the expected reason.
- Each phase ends with the coverage required by Constitution Principle III, all branches included.
- Tasks changing the same file are done one after the other.
- Commit after each test and implementation pair, or logical group.

### Parallel Opportunities

- **Foundational**: T005 to T010 together, then T011 to T014
- **US1**: T017 to T022 together, then T023 to T025
- **US2**: T029, T030 and T032 together; T033 and T034; T042 and T043
- **US7**: T052 to T054 together
- **US8**: T058 and T059 together
- **US6**: T066 to T068 together

## Parallel Example: User Story 1

```bash
Task: "Tests for the encrypted PDF in tests/unit/test_sealed.py"
Task: "Tests for final-send conditions in tests/unit/test_engine_final.py"
Task: "Tests for the final email in tests/contract/test_emails_final.py"
```

---

## Implementation Strategy

1. **MVP**: Setup, Foundational, US1, US2 and the first part of US5 (T001 to T045). US1 alone must not be used for real,
   because it cannot see proofs of life.
2. **Safe daily use**: US3 and US4 (T046 to T051), before entrusting it with a real message.
3. **Recipient tests and status by email**: US7 and US8 (T052 to T061).
4. **Dry run and languages**: rest of US5, then US6 (T062 to T070).
5. **Release**: Polish (T071 to T077), including the human tasks.
