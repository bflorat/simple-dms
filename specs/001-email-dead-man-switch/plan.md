# Implementation Plan: Email Dead Man's Switch

**Branch**: `001-email-dead-man-switch` | **Date**: 2026-12-22 | **Spec**: [spec.md](./spec.md)

## Summary

A Python command-line tool, packaged as a container image and run by a Kubernetes Deployment with one
pod. Its `run` command performs a check every 30 seconds by default: it reads proofs of life over
IMAP, updates a small state file, and sends any due alert, warning or final email over SMTP. The final message is
turned into a passphrase-protected PDF on the user's own computer, so recipients can open it without
special software and the plaintext never enters the cluster. The passphrase is kept in the Kubernetes
Secret, so that dry runs can be requested by email.

## Technical Context

**Language/Version**: Python 3.12 or later

**Primary Dependencies**: `fpdf2` (PDF) and `cryptography` (AES-256, used by fpdf2). Everything else
uses the standard library: `imaplib`, `smtplib`, `email`, `ssl`, `hashlib`, `hmac`, `tomllib`,
`json`, `gettext`, `argparse`, `fcntl`.

**Storage**: Kubernetes Secret for the TOML configuration and encrypted PDF with its
verification file; PersistentVolumeClaim for the JSON state and JSON Lines event log

**Testing**: `pytest`; development-only `aiosmtpd` and `trustme` (local TLS mail server), `pypdf`
(opening generated PDFs), `Babel` (translation catalogs)

**Target Platform**: Kubernetes, as a single-replica Deployment running a Linux container. `init` and `seal` run on the
user's computer from the same image.

**Project Type**: CLI

**Performance Goals**: A normal check finishes within 30 seconds; network operations time out after
30 seconds each

**Constraints**: One replica only; non-root container with a read-only root filesystem; no
secret in arguments, logs or output; safe after an interruption at any point

**Scale/Scope**: One switch per installation, a few recipients, 18 languages

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Before research | After design | How the design complies |
|-----------|-----------------|--------------|-------------------------|
| I. Simplicity and CLI-Only | Pass | Pass | One package, no database. The permanent process is a plain loop, needed for 30-second checks. Two direct runtime dependencies, justified below. |
| II. Security and Privacy | Pass | Pass with one justified deviation | Message encrypted at setup by an established library; verified TLS; redacted logs. One recorded deviation on Secret file permissions, see Complexity Tracking. |
| III. Test-First | Pass | Pass | Clock, mailbox and sender are injected, so all behavior is testable without waiting or real email. |
| IV. Observability | Pass | Pass | JSON Lines event log and `status` command, see [contracts/cli.md](./contracts/cli.md). |
| V. Trigger Safety and Robustness | Pass | Pass | Final-send conditions are held in one pure function; state is written atomically; `rehearse` is the constitution's dry-run mode, which contacts no recipient; the separate dry run tests recipients on request. |

### Dependency justification

- **`fpdf2`**: the standard library cannot create PDF files. The reasons for choosing PDF are in
  [research.md](./research.md#r1-final-message-format). It brings in `fonttools` and `pillow`.
- **`cryptography`**: the standard library has no AES. fpdf2 requires this package for AES-256. It
  brings in `cffi` and `pycparser`.

Maintenance evidence, from PyPI on 2026-12-23:

| Package | Version | Released | Releases in 12 months |
|---------|---------|----------|-----------------------|
| `fpdf2` | 2.9.0 | 2026-10-29 | 5 |
| `cryptography` | 51.0.1 | 2026-12-04 | 13 |
| `fonttools` (indirect) | 4.69.1 | 2026-11-25 | 11 |
| `pillow` (indirect) | 13.0.0 | 2026-10-16 | 5 |
| `cffi` (indirect) | 2.1.1 | 2026-08-03 | 2 |
| `pycparser` (indirect) | 3.12 | 2026-10-22 | 4 |

PyPI lists one open advisory for these versions: `CVE-2026-137940` in `pillow` 13.0.0, with no fixed
version yet. A crafted image can crash programs that use its `ImageMath` module. simple-dms processes
no images, so it is not expected to be affected. Update `pillow` when a fix is released.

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
└── tasks.md             # Created later by /speckit-tasks
```

### Source Code (repository root)

```text
pyproject.toml
uv.lock
Containerfile
README.md
deploy/                  # Kustomize
├── base/                # Deployment and PersistentVolumeClaim
└── overlays/example/    # To copy: namespace, image, storage and Secret
src/simple_dms/
├── cli.py               # Commands, prompts and exit codes
├── config.py            # Configuration loading and validation
├── state.py             # State file, atomic writes and lock
├── engine.py            # Pure decision logic: what is due now?
├── check.py             # Runs one check: read, decide, send, record
├── loop.py              # Repeats checks at the configured interval
├── mailbox.py           # IMAP reading
├── proof.py             # Proof-of-life validation
├── sender.py            # SMTP sending
├── messages.py          # Alert, warning and final email content
├── sealed.py            # Encrypted PDF and verification file
├── dryrun.py            # Recipient dry run
├── events.py            # Structured event log
├── i18n.py              # Language selection
├── fonts/               # Bundled fonts and their licenses
└── locales/<lang>/LC_MESSAGES/simple_dms.{po,mo}
tests/
├── unit/
├── integration/         # Local TLS SMTP server and scripted IMAP server
└── contract/            # CLI, configuration, emails and translations
```

**Structure Decision**: A single flat package. `engine.py` performs no input or output, so every
rule about when to send can be tested exhaustively with a simulated clock. Kubernetes appears only
in `deploy/`: the Python code never calls its API.

## Delivery Order

1. Configuration, state, event log and decision logic (foundation)
2. Proof of life, final delivery, image and manifests (US1 and US2, both P1): the first usable
   version, in English
3. Alerts, unreadable-mailbox handling and recipient dry run (US3, US4 and US7)
4. Status details, rehearsal and disarming (US5)
5. Translations and their review (US6)

US1 depends on the notice rule (FR-012), so the minimum version of alerts is delivered with step 2.
All text goes through `gettext` from the start, so step 5 adds only catalogs.

## Risks

| Risk | Mitigation |
|------|------------|
| Provider refuses password-based IMAP or SMTP | `arm` tests both. OAuth2 is out of scope; see [R3](./research.md#r3-mail-access). |
| Proof of life classified as spam | The junk folder is also read. |
| Final email classified as spam by the recipient's provider | The recipient dry run reveals this in advance. Recipients can then trust the service address. |
| Weak passphrase attacked offline | Minimum length of 16 characters, enforced by the configuration. |
| Secret exposed in the cluster | It holds both the PDF and its passphrase, so whoever reads it can read the message. Restrict access to the namespace, encrypt Secrets at rest and in Git. Accepted by the user. |
| Characters that the PDF cannot display correctly | Sealing is refused and the characters are listed. Scripts needing complex layout are not supported. |
| Pod stopped or failing | The tool cannot report that it is not running. `status` shows the last check, and the README recommends a cluster alert when the pod is not ready or keeps restarting. |
| Provider limits frequent logins | 30 seconds means about 2,900 logins a day. The interval is a setting, and failures wait for the retry interval. |
| State volume lost | `check` fails with an explicit error and sends nothing. Back up the volume. |
| Cluster lost permanently | Not covered, as stated in the spec's assumptions. |

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| Principle II requires secret files to be accessible only to their owner. Files mounted from a Kubernetes Secret belong to root and are readable by the pod's group (`0440`). | A non-root container can read a mounted Secret only through its group. Only the simple-dms process runs in the pod, so no other user gains access. | Running as root with mode `0400` would follow the rule literally but give the process far more privileges. |
