---

description: "Task list for the Email Dead Man's Switch"
---

# Tasks: Email Dead Man's Switch

**Input**: Design documents from `/specs/001-email-dead-man-switch/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: Required. Constitution Principle III imposes strict TDD: each test task is written first
and must be seen to fail for the expected reason before its implementation starts.

**Organization**: Tasks are grouped by user story. Story numbers follow spec.md; phases follow
priority, so US7 (P2) comes before US5 and US6 (P3).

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

- [ ] T001 Create `pyproject.toml` (Python 3.12+, `simple-dms` entry point, runtime dependencies `fpdf2` and `cryptography` only, development dependencies from plan.md plus `ruff`), the `src/simple_dms/` package and the `tests/unit/`, `tests/integration/`, `tests/contract/` directories, then generate `uv.lock`
- [ ] T002 [P] Create `.gitignore` covering Python artifacts, `config.toml`, `final.pdf` and `final.check`
- [ ] T003 [P] Configure `ruff` and `pytest` in `pyproject.toml`, making tests fail on any non-local network connection through `tests/conftest.py`
- [ ] T004 [P] Add a Noto Sans font covering Latin, Greek and Cyrillic, with its license, in `src/simple_dms/fonts/`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Components used by every story

**⚠️ CRITICAL**: No user story work can begin until this phase is complete

### Tests

- [ ] T005 [P] Create the controllable clock and in-memory fake mailbox and sender in `tests/fakes.py`
- [ ] T006 [P] Write tests for every rule, default and error message in contracts/configuration.md, including unknown keys and file permissions, in `tests/contract/test_configuration.py`
- [ ] T007 [P] Write tests for state validation, atomic writes, interruption at each write step, missing or corrupt files and lock timeout in `tests/unit/test_state.py`
- [ ] T008 [P] Write tests for event format, stdout and file outputs, omission of routine and repeated events from the file, and redaction in `tests/unit/test_events.py`
- [ ] T009 [P] Write tests for language selection, system-language use before configuration and English fallback in `tests/unit/test_i18n.py`
- [ ] T010 [P] Write tests for TLS, STARTTLS, certificate rejection, timeouts, authentication failure, one addressee per email and blocking of texts containing a secret in `tests/integration/test_sender.py`, using a local `aiosmtpd` server with `trustme` certificates

### Implementation

- [ ] T011 [P] Implement configuration loading and validation in `src/simple_dms/config.py`
- [ ] T012 [P] Implement the state, its lock and atomic writes in `src/simple_dms/state.py`, enforcing the constraints of data-model.md `State.version`, `State.status`, `State.armed_at`, `State.timing`, `State.deadline`, `State.last_errors` and `Delivery.status`
- [ ] T013 [P] Implement the event log in `src/simple_dms/events.py`, accepting only the names defined by data-model.md `Event.event`
- [ ] T014 [P] Implement language selection and time display (ISO 8601 with offset, configured time zone) in `src/simple_dms/i18n.py`
- [ ] T015 Implement SMTP sending with the secret, passphrase and credential check in `src/simple_dms/sender.py` (depends on T011, T013)
- [ ] T016 Implement the command-line skeleton in `src/simple_dms/cli.py`: subcommand dispatch, exit codes from contracts/cli.md, errors on stderr, `--help` and `--version`

**Checkpoint**: Foundation ready

---

## Phase 3: User Story 1 - Deliver the final message (Priority: P1) 🎯 MVP, part 1

**Goal**: An armed switch delivers the encrypted message to every recipient after the deadline.

**Independent Test**: Arm with test addresses and a fake mailbox containing no proof of life, advance
the clock past the deadline, then open the received PDF with the passphrase.

> This phase includes the minimum version of alerts, because FR-012 forbids a final email without
> prior notice.

### Tests for User Story 1

- [ ] T017 [P] [US1] Write tests for PDF encryption, wrong passphrase, exact text recovery with `pypdf`, refused characters, extra fonts and every `final.check` mismatch in `tests/unit/test_sealed.py`
- [ ] T018 [P] [US1] Write tests for every final-send condition in data-model.md "Decision for one check", alone and combined, including clock errors and the minimum notice, in `tests/unit/test_engine_final.py`
- [ ] T019 [P] [US1] Write tests for the alert, final and message-error emails against contracts/emails.md in `tests/contract/test_emails_final.py`
- [ ] T020 [P] [US1] Write tests for `init`, `seal`, `arm`, `check` and `run`, including every `arm` refusal and its late-alert warning, in `tests/contract/test_cli_delivery.py`
- [ ] T021 [P] [US1] Write tests for full delivery, partial failure and retry, interruption before and after each send, mismatch at delivery, and silence after delivery in `tests/integration/test_delivery.py`
- [ ] T022 [P] [US1] Write tests for the check interval, configuration reload, recovery from expected errors, exit on unexpected ones and termination during a send in `tests/unit/test_loop.py`

### Implementation for User Story 1

- [ ] T023 [P] [US1] Implement PDF creation, character checks and the verification file (research.md R1 and R9) in `src/simple_dms/sealed.py`
- [ ] T024 [P] [US1] Implement the deadline, due-alert and final-send decisions as pure functions in `src/simple_dms/engine.py`
- [ ] T025 [P] [US1] Implement the alert, final and message-error emails in `src/simple_dms/messages.py`
- [ ] T026 [US1] Implement one check in `src/simple_dms/check.py`: lock, clock check, alert, per-recipient delivery and retry interval, saving data-model.md `Delivery.status` before and after each send, with the mailbox passed in as an interface (depends on T023, T024, T025)
- [ ] T027 [US1] Implement the loop and termination handling in `src/simple_dms/loop.py` (depends on T026)
- [ ] T028 [US1] Add `init`, `seal`, `arm`, `check` and `run` to `src/simple_dms/cli.py` (depends on T027)

**Checkpoint**: Delivery works with a fake mailbox. **Do not arm a real switch yet**: proofs of life
are not read until US2 is complete.

---

## Phase 4: User Story 2 - Prove being alive by email (Priority: P1) 🎯 MVP, part 2

**Goal**: An email containing the secret restarts the countdown.

**Independent Test**: Put valid and invalid emails in a scripted mailbox, run a check for each, and
verify that only valid ones move the deadline.

### Tests for User Story 2

- [ ] T029 [P] [US2] Write tests for sender matching, secret recognition in text, HTML, wrapped and differently encoded bodies, several `From` addresses, bounces and each automatic-reply header in `tests/unit/test_proof.py`, with sample emails in `tests/fixtures/emails/`
- [ ] T030 [P] [US2] Create a scripted IMAP server over TLS in `tests/integration/imap_server.py`
- [ ] T031 [US2] Write tests for read-only access, junk-folder detection, `INTERNALDATE` handling, the 1 MiB limit, timeouts, bad certificates and connection loss at each command in `tests/integration/test_mailbox.py` (depends on T030)
- [ ] T032 [P] [US2] Write tests for repeated emails, emails received before arming, future reception times, proof after the deadline, during partial delivery and after delivery in `tests/integration/test_proof_of_life.py`

### Implementation for User Story 2

- [ ] T033 [P] [US2] Implement proof-of-life validation (research.md R4) in `src/simple_dms/proof.py`
- [ ] T034 [P] [US2] Implement IMAP reading in `src/simple_dms/mailbox.py`
- [ ] T035 [US2] Add countdown restart to `src/simple_dms/engine.py`, respecting data-model.md `State.deadline`, and the "Delivery interrupted" email to `src/simple_dms/messages.py`
- [ ] T036 [US2] Connect mailbox reading to `src/simple_dms/check.py`, cancel remaining sends when needed, and make `arm` in `src/simple_dms/cli.py` test every folder (depends on T033, T034, T035)

### Packaging

- [ ] T037 [P] [US2] Create `Containerfile`: locked dependencies, time zone data, non-root user, read-only root filesystem support, default command `run`
- [ ] T038 [P] [US2] Create the Deployment and PersistentVolumeClaim with the settings of research.md R2 in `deploy/base/`, and the example with `secretGenerator` in `deploy/overlays/example/`
- [ ] T039 [US2] Validate the manifests with `kubectl kustomize deploy/overlays/example`, then the image and pod in a local cluster by following the deployment steps of `specs/001-email-dead-man-switch/quickstart.md` (depends on T036, T037, T038)
- [ ] T040 [US2] Write installation, configuration, arming and Secret-protection instructions in `README.md`

**Checkpoint**: MVP. The switch can be used in English, with `status` still missing.

---

## Phase 5: User Story 3 - Be alerted before the deadline (Priority: P2)

**Goal**: Each scheduled alert is sent once, and missed ones are combined.

**Independent Test**: Advance the clock through the schedule and check the alerts received.

- [ ] T041 [P] [US3] Write tests for the whole schedule, custom schedules, alerts combined after downtime, downtime beyond the deadline, cancellation by a proof of life and failed alerts in `tests/unit/test_engine_alerts.py`
- [ ] T042 [P] [US3] Write a one-year simulation with random proofs of life, outages and restarts in `tests/integration/test_simulated_year.py`, verifying SC-001 and SC-003
- [ ] T043 [US3] Complete alert scheduling and combination in `src/simple_dms/engine.py` and `src/simple_dms/check.py`, following data-model.md `State.alerts_sent` and `State.first_alert_at`

**Checkpoint**: Forgetting a proof of life produces a reliable series of alerts

---

## Phase 6: User Story 4 - Handle an unreadable mailbox safely (Priority: P2)

**Goal**: An unreadable mailbox holds the final email and warns the monitored person.

**Independent Test**: Make the mailbox fail past the deadline, then restore it.

- [ ] T044 [P] [US4] Write tests for login, network, certificate and folder failures, the retry interval, one warning per warning interval, a failing warning, the held final email and recovery in `tests/integration/test_mailbox_failure.py`
- [ ] T045 [US4] Add the mailbox warning to `src/simple_dms/messages.py`, with a redacted error
- [ ] T046 [US4] Implement mailbox retries, warnings and unresolved errors in `src/simple_dms/check.py`, following data-model.md `State.retry_mailbox_at` and `State.last_mailbox_warning_at` (depends on T045)

**Checkpoint**: A technical failure can no longer cause an unwarranted final email

---

## Phase 7: User Story 7 - Check that recipients can open the message (Priority: P2)

**Goal**: The monitored person requests a test of every recipient by email, or the user runs one from
the command line.

**Independent Test**: Request a dry run by email, open each `test.pdf`, and compare the codes with
the report.

### Tests for User Story 7

- [ ] T047 [P] [US7] Write tests for code format and uniqueness, passphrase mismatch, failure for one recipient, and absence of codes from emails to recipients and from logs in `tests/unit/test_dryrun.py`
- [ ] T048 [P] [US7] Write tests for the dry-run and report emails, including `Reply-To` and the test marker, in `tests/contract/test_emails_dryrun.py`
- [ ] T049 [P] [US7] Write tests for subject matching, missing secret, replies to alerts, several waiting requests, repeated checks, interruption, and requests while disarmed or delivering in `tests/integration/test_dryrun_request.py`
- [ ] T050 [P] [US7] Write tests for the `dry-run` command, its confirmation, `--recipient` and exit codes in `tests/contract/test_cli_dryrun.py`

### Implementation for User Story 7

- [ ] T051 [P] [US7] Add the dry-run and report emails to `src/simple_dms/messages.py`
- [ ] T052 [US7] Implement the dry run in `src/simple_dms/dryrun.py`, reusing `src/simple_dms/sealed.py` (depends on T051)
- [ ] T053 [US7] Detect requests in `src/simple_dms/check.py`, saving data-model.md `State.last_dry_run_request_at` before sending, so that a dry-run failure neither blocks other steps nor delays other emails (depends on T052)
- [ ] T054 [US7] Add `dry-run` to `src/simple_dms/cli.py` and document both ways to start it in `README.md` (depends on T052)

**Checkpoint**: Recipients can be tested at any time

---

## Phase 8: User Story 5 - Verify and control the switch (Priority: P3)

**Goal**: The user can query, rehearse and disarm the switch.

**Independent Test**: Run each command on a test switch and verify that no recipient is contacted.

- [ ] T055 [P] [US5] Write tests for `status` in each state, its stable JSON keys, pending timing changes and errors in `tests/contract/test_cli_status.py`
- [ ] T056 [P] [US5] Write tests for `rehearse`, `rehearse --send`, `disarm` during each state, and unchanged state after a rehearsal in `tests/contract/test_cli_control.py`
- [ ] T057 [US5] Implement `status` in `src/simple_dms/cli.py`
- [ ] T058 [US5] Implement `rehearse` and `disarm` in `src/simple_dms/cli.py`, and document the three commands in `README.md` (depends on T057)

**Checkpoint**: All functions are available in English

---

## Phase 9: User Story 6 - Use the tool in one's own language (Priority: P3)

**Goal**: All text is available in the 18 supported languages.

**Independent Test**: Generate every output and email in each language and look for missing text.

- [ ] T059 [P] [US6] Write tests for complete catalogs, matching placeholders, up-to-date `.mo` files, every email and command in every language, and an unchanged final message in `tests/contract/test_translations.py`
- [ ] T060 [US6] Extract all text to `src/simple_dms/locales/simple_dms.pot` and create the 17 non-English catalogs under `src/simple_dms/locales/` (depends on all previous stories)
- [ ] T061 [P] [US6] Translate French, Spanish, German, Italian, Portuguese and Dutch in `src/simple_dms/locales/{fr,es,de,it,pt,nl}/LC_MESSAGES/simple_dms.po`
- [ ] T062 [P] [US6] Translate Polish, Czech, Romanian, Swedish, Danish and Greek in `src/simple_dms/locales/{pl,cs,ro,sv,da,el}/LC_MESSAGES/simple_dms.po`
- [ ] T063 [P] [US6] Translate Ukrainian, Turkish, Simplified Chinese, Japanese and Korean in `src/simple_dms/locales/{uk,tr,zh_CN,ja,ko}/LC_MESSAGES/simple_dms.po`
- [ ] T064 [US6] Compile the catalogs and use English in the PDF explanation when no suitable font is available, in `src/simple_dms/dryrun.py` (depends on T061, T062, T063)
- [ ] T065 [US6] **Human task**: have a fluent speaker review the decryption instructions in each language, and record the reviews in `src/simple_dms/locales/REVIEWS.md`

**Checkpoint**: All stories complete

---

## Phase 10: Polish & Cross-Cutting Concerns

- [ ] T066 [P] Write a leak test that runs every scenario and searches all files, logs, outputs and emails for secrets and plaintext in `tests/integration/test_leaks.py`, verifying SC-006, and fix any leak found
- [ ] T067 [P] Document backups, monitoring of the pod, time synchronization, mail-provider requirements and upgrades in `README.md`, after rechecking current provider rules
- [ ] T068 Recheck that every dependency in `uv.lock` is needed, maintained and free of applicable advisories, including `CVE-2026-137940` in `pillow`, and update `specs/001-email-dead-man-switch/plan.md`
- [ ] T069 Review the code against every principle in `.specify/memory/constitution.md` and correct any deviation
- [ ] T070 **Human task**: complete the real-mail validation in `specs/001-email-dead-man-switch/quickstart.md` with addresses you own, including opening `message.pdf` on a computer and a phone
- [ ] T071 **Human task**: have ten non-technical testers open a final message, and record the results for SC-004 in `specs/001-email-dead-man-switch/quickstart.md`

---

## Dependencies & Execution Order

```text
Setup → Foundational → US1 → US2 (MVP) ─┬→ US3 ─┐
                                        ├→ US4 ─┼→ US6 → Polish
                                        ├→ US7 ─┤
                                        └→ US5 ─┘
```

- **US2 depends on US1**: it restarts the countdown that US1 creates.
- **US3, US4, US7 and US5** depend only on the MVP. They can be done in any order, but several change
  `check.py`, `messages.py` or `cli.py`, so parallel work on them requires merging.
- **US6 comes last**, so that text is translated only once.

### Within Each User Story

- Tests are written first and must fail for the expected reason.
- Tasks changing the same file are done one after the other.
- Commit after each test and implementation pair, or logical group.

### Parallel Opportunities

- **Foundational**: T005 to T010 together, then T011 to T014
- **US1**: T017 to T022 together, then T023 to T025
- **US2**: T029, T030 and T032 together; T033 and T034; T037 and T038
- **US7**: T047 to T050 together
- **US6**: T061 to T063 together

## Parallel Example: User Story 1

```bash
Task: "Tests for the encrypted PDF in tests/unit/test_sealed.py"
Task: "Tests for final-send conditions in tests/unit/test_engine_final.py"
Task: "Tests for the final email in tests/contract/test_emails_final.py"
```

---

## Implementation Strategy

1. **MVP**: Setup, Foundational, US1 and US2 (T001 to T040). US1 alone must not be used for real,
   because it cannot see proofs of life.
2. **Safe daily use**: US3 and US4 (T041 to T046), before entrusting it with a real message.
3. **Recipient tests**: US7 (T047 to T054).
4. **Control and languages**: US5, then US6 (T055 to T065).
5. **Release**: Polish (T066 to T071), including the human tasks.
