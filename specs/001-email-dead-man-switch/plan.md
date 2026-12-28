# Implementation Plan: Email Dead Man's Switch

> **SECRET_1**: proof-of-life secret. **SECRET_2**: PDF passphrase. **SECRET_3**: service account
> password. **K8S_1**: Kubernetes Secret supplied by the user. **K8S_2**: last valid copy of K8S_1,
> saved by the tool. Details in [spec.md](./spec.md#names-of-the-secrets).

**Branch**: `001-email-dead-man-switch` | **Date**: 2026-12-22, revised 2026-12-23 | **Spec**:
[spec.md](./spec.md)

## Summary

A Python command-line tool, packaged as a container image and run by a Kubernetes Deployment with
one pod. Its `run` command performs a check every 5 minutes by default: it reads proofs of life
and status requests over IMAP, updates a small state file, and sends any due reply, alert, warning
or final email over SMTP. The final message is turned into a PDF protected by SECRET_2 on the
user's own computer, so recipients can open it without special software and the plaintext never
enters the cluster. SECRET_2 stays in the user's vault and is entered only when a command run on
that computer asks for it: `seal` and recipient rehearsals. A configuration change takes effect as
soon as it is validated; an invalid one leaves the previous configuration in use.

## Technical Context

**Language/Version**: Python 3.12 or later

**Primary Dependencies**: `fpdf2` (PDF) and `cryptography` (AES-256, used by fpdf2). Everything
else uses the standard library: `imaplib`, `smtplib`, `email`, `html`, `ssl`, `hashlib`, `hmac`,
`tomllib`, `json`, `gettext`, `argparse`, `getpass`, `fcntl`, `urllib`.

**Storage**: K8S_1 for the TOML configuration and encrypted PDF with its verification file; K8S_2
for the last valid copy of them; PersistentVolumeClaim for the JSON state and JSON Lines event log

**Testing**: `pytest`; development-only `aiosmtpd` and `trustme` (local TLS mail server), `pypdf`
(opening generated PDFs), `Babel` (translation catalogs), `pytest-cov` (line and branch coverage),
`ruff` (style and static checks)

**Target Platform**: Kubernetes, as a single-replica Deployment running a Linux container. `init`,
`seal` and recipient rehearsals run on the user's computer from the same image.

**Project Type**: CLI

**Performance Goals**: A normal check finishes within 30 seconds; network operations time out after
30 seconds each

**Constraints**: One replica only; non-root container with a read-only root filesystem; no secret in
arguments, logs or output; safe after an interruption at any point

**Scale/Scope**: One switch per installation, a few recipients, 18 languages

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Before research | After design | How the design complies |
|-----------|-----------------|--------------|-------------------------|
| I. Simplicity and CLI-Only | Pass | Pass | One package, no database. The permanent process is a plain loop, which also keeps a pod available for commands. Two direct runtime dependencies, justified below. |
| II. Security and Privacy | Pass | Pass with one justified deviation | Message encrypted at setup by an established library; verified TLS; redacted logs. One recorded deviation on the file permissions of K8S_1 and K8S_2, see Complexity Tracking. |
| III. Test-First | Pass | Pass | Line and branch coverage measured on every test run: 98% minimum overall, 100% for critical modules. Clock, mailbox and sender are injected, so all behavior is testable without waiting or real email. |
| IV. Observability | Pass | Pass | JSON Lines event log, `status` command, status by email and readiness probe, see [contracts/cli.md](./contracts/cli.md). |
| V. Trigger Safety and Robustness | Pass | Pass with one justified deviation | Final-send conditions are held in one pure function; state is written atomically; `dry-run` never contacts recipients, and `rehearse` does so only after confirmation; an invalid configuration change never replaces the last valid one; a valid one restarts the countdown, so a new alert and the full minimum notice are always required. One recorded deviation on a new configuration whose login is refused, or when no usable copy of the configuration is left, see Complexity Tracking. |

The tool updates K8S_2 through the Kubernetes API. This is accepted under Principle I because it
keeps secrets out of the volume and its backups (Principle II), needs no dependency, and normal
checks work without it.

### Dependency justification

- **`fpdf2`**: the standard library cannot create PDF files. The reasons for choosing PDF are in
  [research.md](./research.md#r1-final-message-format). It brings in `fonttools` and `pillow`.
- **`cryptography`**: the standard library has no AES. fpdf2 requires this package for AES-256. It
  brings in `cffi` and `pycparser`.

Maintenance evidence, from PyPI, checked again on 2026-12-24 (every locked version is the latest):

| Package | Version | Released | Releases in 12 months |
|---------|---------|----------|-----------------------|
| `fpdf2` | 2.9.0 | 2026-10-29 | 5 |
| `cryptography` | 51.0.1 | 2026-12-04 | 13 |
| `fonttools` (indirect) | 4.69.1 | 2026-11-25 | 11 |
| `pillow` (indirect) | 13.0.0 | 2026-10-16 | 5 |
| `cffi` (indirect) | 2.1.1 | 2026-08-03 | 2 |
| `pycparser` (indirect) | 3.12 | 2026-10-22 | 4 |

All 22 packages of `uv.lock` were checked against the OSV database on 2026-12-24. It lists one open
advisory: `CVE-2026-137940` (`GHSA-rr9w-vmjp-9cg9`, moderate) in `pillow` 13.0.0, with no fixed
version yet. An integer division or modulo in `ImageMath` can crash the program. It does not apply:
neither simple-dms, `fpdf2` nor `fonttools` uses `ImageMath`, and simple-dms processes no images.
Update `pillow` when a fix is released.

Every direct dependency is used: `fpdf2` by `sealed.py`, `cryptography` by the encryption of `fpdf2`,
which needs it but does not declare it. `sealed.py` also imports `fontTools`, always installed by
`fpdf2`. The development dependencies are all used by the tests or the checks, and are not in the
image. Two of them have had no release for more than a year, `aiosmtpd` (2024-05) and `trustme`
(2025-01), but both repositories received changes in December 2026.

## Project Structure

### Documentation (this feature)

```text
specs/001-email-dead-man-switch/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── cli.md
│   ├── configuration.md
│   └── emails.md
└── tasks.md             # Maintained by /speckit-tasks
```

### Source Code (repository root)

```text
pyproject.toml
uv.lock
Containerfile
README.md
src/simple_dms/
├── cli.py               # Commands, prompts and exit codes
├── config.py            # Configuration loading and validation
├── active.py            # Applies valid configuration changes, keeps the last valid one
├── kube.py              # Updates K8S_2
├── state.py             # State file, atomic writes and lock
├── engine.py            # Pure decision logic: what is due now?
├── check.py             # Runs one check: read, decide, answer requests, send, record
├── loop.py              # Repeats checks at the configured interval
├── mailbox.py           # IMAP reading
├── proof.py             # Validates incoming emails and determines their purpose
├── sender.py            # SMTP sending
├── messages.py          # Content of every email
├── sealed.py            # Encrypted PDF and verification file
├── rehearsal.py         # Recipient rehearsal
├── events.py            # Structured event log
├── i18n.py              # Language selection
├── deploy/              # Kustomize files written by init
│   ├── kustomization.yaml   # Namespace, image, storage and K8S_1
│   └── base/            # Deployment, volume claim, K8S_2 and its permissions
├── fonts/               # Bundled fonts and their licenses
└── locales/<lang>/LC_MESSAGES/simple_dms.{po,mo}
tests/
├── check_coverage.py    # Requires 100% for critical modules
├── unit/
├── integration/         # Local TLS SMTP server and scripted IMAP server, run_mail_servers.py
└── contract/            # CLI, configuration, emails and translations
```

**Structure Decision**: A single flat package. `engine.py` performs no input or output, so every
rule about when to send can be tested exhaustively with a simulated clock. Kubernetes appears only
in `src/simple_dms/deploy/` and in `kube.py`, which updates K8S_2 and nothing else.

## Delivery Order

1. Configuration, state, event log and decision logic (foundation)
2. Proof of life, final delivery, configuration changes, `status`, `disarm`, image and manifests
   (US1, US2 and part of US5): the first usable version, in English
3. Alerts, unreadable-mailbox handling, recipient rehearsal and status requests (US3, US4, US7 and
   US8)
4. Dry run (rest of US5)
5. Translations and their review (US6)

US1 depends on the notice rule (FR-012), so the minimum version of alerts is delivered with step 2.
All text goes through `gettext` from the start, so step 5 adds only catalogs.

## Risks

| Risk | Mitigation |
|------|------------|
| Provider refuses password-based IMAP or SMTP | `arm` tests both. OAuth2 is out of scope; see [R3](./research.md#r3-mail-access). |
| Proof of life classified as spam | The junk folder is also read. If the mail server does not identify it, `arm` and `status` say so (FR-062). |
| Final email classified as spam by the recipient's provider | The recipient rehearsal reveals this in advance. Recipients can then trust the service address. |
| Weak SECRET_2 attacked offline | Minimum length of 16 characters and complexity rules (FR-056), enforced when sealing. A known quotation can still meet them, so the README recommends several words chosen at random. |
| K8S_1 or K8S_2 exposed in the cluster | The reader gets SECRET_1, SECRET_3 and the encrypted PDF, but not SECRET_2. Restrict access to the namespace, encrypt both at rest, and K8S_1 in Git. |
| Old versions of K8S_1 left in the cluster | Each change leaves the previous Secret, with its SECRET_1, SECRET_3 and encrypted message. The README gives the cleanup step to follow after each confirmed change. |
| SECRET_2 deployed by mistake | It is accepted only at a prompt, on the user's computer. A `passphrase` setting is a configuration error. |
| SECRET_2 lost by the user | Recipients can still open the current message. A new message needs a new SECRET_2, shared again. The README recommends a vault that is backed up. |
| Characters that the PDF cannot display correctly | Sealing is refused and the characters are listed. Scripts needing complex layout are not supported. |
| Pod stopped or failing | The tool cannot report that it is not running. The readiness probe marks the pod as not ready when checks stop, `status` shows the last check, and the README recommends a cluster alert on either condition. |
| Malicious email sent to the service account | Received content is only compared, never executed, copied or logged. The size is checked before downloading, emails are handled one at a time, and an unreadable one is rejected without stopping the checks. See [R4](./research.md#r4-recognizing-a-proof-of-life). |
| SECRET_1 guessed | The attacker can only delay the final email. Each unexpected proof-of-life confirmation reveals it. |
| Duration shortened by mistake | The countdown restarts at the change, a new alert and the full minimum notice are always required, and the confirmation shows the new deadline. |
| Automated process changing K8S_1 regularly, such as password rotation | Each change postpones the final email. The README warns against it, and each change is confirmed by email. |
| K8S_2 cannot be updated | Checks continue with K8S_1, the error is logged and saving is retried. |
| Provider limits frequent logins | The default interval of 5 minutes means 288 logins a day for reading. It is a setting. |
| Provider blocks the account after refused logins | The wait doubles after each refusal, up to 6 hours, for reading and sending together (FR-059). |
| New configuration refused at login, even temporarily | The switch becomes `failed`, so the final email would not be sent (FR-061). One warning email is attempted, and logs, `status` and the readiness probe report it. The README asks the user to check `status` after every change of password. |
| No usable configuration left | The switch becomes `failed` and does nothing more (FR-061). Logs, `status` and the readiness probe report it. No email can be sent. |
| Password expired or revoked, especially after the person's death | The final email stays on hold without a time limit, because a proof of life could be waiting. Warnings and `status` report it. The README recommends an app password that does not expire. |
| State volume lost | `check` fails with an explicit error and sends nothing. Back up the volume. |
| Cluster lost permanently | Not covered, as stated in the spec's assumptions. |

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| Principle II requires secret files to be accessible only to their owner. Files mounted from K8S_1 and K8S_2 belong to root and are readable by the pod's group (`0440`). | A non-root container can read a mounted Secret only through its group. Only the simple-dms process runs in the pod, so no other user gains access. | Running as root with mode `0400` would follow the rule literally but give the process far more privileges. |
| Principle V requires that a temporary failure never needs user action. If the mail server refuses the login of a new configuration, even temporarily, or if no usable copy of the configuration is left, the switch becomes `failed` until the user acts (FR-061). | The user chose this on 2026-12-23. A refused login is detected just after they deploy a change, when they are available, and stopping avoids repeated logins to an account that may be blocked. | Retrying the new configuration automatically follows the principle, but needs its own waiting rules and stored state. |
