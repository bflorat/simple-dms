# simple-dms Constitution

simple-dms is a dead man's switch: a command-line tool that sends a final encrypted email when
the user has not proved they are alive within a configured time. Before that, it can send several
alert emails reminding the user to perform the proof-of-life action.

simple-dms is a sensitive tool: it holds private information, and a mistake can be irreversible. It
MUST be rock solid. When goals conflict, reliability and security take precedence over features,
convenience and performance.

## Core Principles

### I. Simplicity and CLI-Only

- All functionality MUST be exposed through the command line. Graphical and web interfaces are
  out of scope.
- Features MUST NOT be built for hypothetical needs; each one MUST trace to an approved spec.
- The tool MUST use as few dependencies as possible. The Python standard library MUST be used
  whenever it is sufficient.
- Each third-party runtime dependency MUST be justified in the plan that introduces it, including
  why the standard library is insufficient, which dependencies it brings with it, and evidence that
  it is actively maintained.
- A runtime dependency that is no longer needed MUST be removed.
- Commands MUST write results to stdout and errors to stderr, and MUST exit non-zero on failure.

**Rationale**: The tool may need to run unattended for years. Every extra component is one more
thing that can break when the user is no longer there to fix it.

### II. Security and Privacy

- The final message MUST be encrypted before it is handed to any mail transport. If encryption
  fails, the message MUST NOT be sent in plaintext.
- Encryption MUST use an established, maintained implementation. Custom cryptography is forbidden.
- Connections to mail servers MUST use TLS with certificate verification.
- Secrets and final message content MUST NOT appear in logs, error output, alert emails,
  command-line arguments or the repository.
- Files holding secrets or final message content MUST be accessible only to their owner.
- The tool MUST NOT send telemetry or contact any service the user has not configured.

**Rationale**: The final message is likely to hold the user's most sensitive information, and a
leak cannot be undone.

### III. Test-First (NON-NEGOTIABLE)

- Tests MUST be written before the code they cover and MUST be seen to fail for the expected
  reason before implementation starts.
- Work MUST follow the red-green-refactor cycle. Every bug fix MUST start with a failing test
  that reproduces the bug.
- Time-dependent behavior MUST be tested with a controllable clock, never with real waiting.
- Automated tests MUST NOT send email to real recipients.
- Test coverage MUST target 100% of the code, including every execution branch and error path. The
  measured line and branch coverage MUST NOT fall below 98%, and the test run MUST fail if it does.
- Code that encrypts, handles secrets, validates proofs of life or decides whether to send MUST have
  100% line and branch coverage.
- Any code excluded from or missed by coverage MUST be justified by a comment next to it. Tests MUST
  verify behavior: running code without checking its result does not count as testing it.

**Rationale**: The critical path runs for real only once, when the user can no longer correct it.
Tests are the only opportunity to see it fail safely.

### IV. Observability

- Every proof of life, deadline evaluation, alert, final send and failure MUST produce a
  structured, timestamped log entry.
- Every email attempt MUST log its outcome, including the error reported on failure.
- The user MUST be able to query the current state from the CLI: last proof of life, next alert,
  final deadline and last error.
- Logs MUST comply with Principle II.

**Rationale**: A switch that has silently stopped working looks exactly like one that is waiting.

### V. Trigger Safety and Robustness

- The final message MUST NOT be sent before the configured deadline has passed without a valid
  proof of life.
- A valid proof of life received before the final send MUST reset the countdown and cancel the
  pending alerts and final send.
- Switch state MUST survive process restarts and reboots. Missing or corrupt state MUST be reported
  as an error and MUST NOT by itself trigger the final send.
- A failed send MUST be retried and MUST NOT be recorded as successful.
- A temporary failure (network, mail server, restart) MUST NOT require user action to recover.
- Every network operation MUST have a timeout.
- An interruption at any point MUST leave the switch in a valid state.
- Every identified failure mode MUST have an automated test.
- Invalid configuration MUST be rejected with an explicit error before the switch is armed.
- A rehearsal mode MUST let the user check alerts and the final send without contacting the final
  recipients.

**Rationale**: Sending too early discloses secrets irreversibly; never sending defeats the
tool's purpose. Both failures are unacceptable.

## Technical Constraints

- The implementation language MUST be Python. The supported versions MUST be declared in the
  project metadata and MUST still receive upstream security fixes.
- Dependencies MUST be pinned through a committed lock file.
- Deadlines MUST be stored and compared in UTC, and displayed with an explicit time zone.
- The deadline and the alert schedule MUST be configurable by the user, not hard-coded.

## Development Workflow

- Each feature MUST follow the Spec Kit sequence: specification, plan, tasks, implementation.
- Each plan MUST include a Constitution Check covering all five principles.
- The full test suite MUST pass before a change is merged into `main`.
- Changes to encryption, secret handling or trigger logic MUST include tests of their failure
  paths, not only of nominal behavior.
- User-visible changes to commands or configuration MUST update the documentation in the same
  change.

## Governance

- This constitution takes precedence over other project practices. Conflicting specs, plans and
  code MUST be corrected, or the constitution amended first.
- **Amendments**: each amendment MUST be a documented change to this file, stating its reason and
  its effect on existing work, and MUST be approved by the project maintainer.
- **Versioning**: this document follows semantic versioning. MAJOR covers incompatible removals or
  redefinitions of principles, MINOR covers new or materially expanded guidance, and PATCH covers
  clarifications without a change in meaning.
- **Compliance**: every plan and every change review MUST verify compliance. A deviation MUST be
  recorded in the plan with its justification and the simpler alternative rejected. Principle III
  admits no deviation.

**Version**: 1.2.0 | **Ratified**: 2026-12-22 | **Last Amended**: 2026-12-23
