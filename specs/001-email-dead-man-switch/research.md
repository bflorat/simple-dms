# Research: Email Dead Man's Switch

## R1. Final message format

**Decision**: A PDF encrypted with AES-256 (PDF security revision 6), created with `fpdf2` and
attached to the final email.

**Rationale**:

- Recipients may be non-technical (SC-004). Most browsers and PDF readers open a protected PDF and
  ask for the passphrase, on computers and phones, usually with nothing to install.
- A prototype with fpdf2 2.9.0 produced a revision 6 file. A wrong passphrase was rejected, the
  right one opened it, and the plaintext was not found in the file.
- The PDF needs no custom cryptography.

**Consequences**:

- The prototype silently dropped characters missing from its font. Sealing MUST compare the message
  with the fonts' coverage and refuse if anything is missing.
- Without a text-shaping library, scripts that need one (such as Arabic or Hindi) or right-to-left
  layout would be displayed incorrectly. Sealing accepts only Latin, Greek, Cyrillic, Chinese,
  Japanese and Korean characters, digits, punctuation and common symbols. It refuses all others.
  A second prototype without `uharfbuzz` produced a PDF whose Latin, Greek and
  Cyrillic text could be extracted exactly.
- PDF key derivation is much faster to attack than a modern one such as Argon2, so the passphrase
  must be strong. The minimum is 16 characters. Only printable ASCII is accepted, which avoids
  keyboard and Unicode normalization differences between devices.
- A Noto font covering Latin, Greek and Cyrillic is bundled. Chinese, Japanese and Korean fonts are
  large, so the user supplies one through `final.extra_fonts`.

**Alternatives considered**:

- **OpenPGP (`gpg --symmetric`)**: strong and simple for the tool, but recipients must install and
  understand specialized software.
- **Encrypted ZIP or 7z**: needs extra software on some systems, and Gmail is reported to block
  some password-protected archives.
- **Self-decrypting HTML page**: HTML attachments resemble phishing and are often blocked, and it
  would require custom code around the cryptography.

## R2. Deployment and scheduling

**Decision**: A Kubernetes Deployment with one replica runs `simple-dms run`, which repeats this
cycle: reload the configuration, perform one check, wait for the check interval (30 seconds by
default).

**Rationale**: The user wants a check every 30 seconds, and a CronJob cannot run more than once a
minute. A loop also avoids starting nearly 3,000 pods a day, and lets the user run commands in the
existing pod with `kubectl exec`. The state holds absolute times, so checks catch up after downtime
without special handling.

**Settings**:

| Setting | Value | Reason |
|---------|-------|--------|
| `replicas` | `1` | Two instances could send duplicates |
| `strategy` | `Recreate` | The old pod stops before the new one starts |
| `terminationGracePeriodSeconds` | `60` | Lets a send in progress finish |
| `automountServiceAccountToken` | `false` | The tool does not use the Kubernetes API |

The container runs as a non-root user with a read-only root filesystem and no added capabilities.
An expected error (mailbox, configuration, state) is logged and the loop continues. An unexpected one
ends the process, and Kubernetes restarts it. Every network operation has a timeout, so a check
cannot block forever.

**Frequency and failures**: Each check opens a new mailbox connection, which is simple and recovers
from any network problem. After a failed read or send, the tool waits for the retry interval
(5 minutes by default), so that it does not trigger the provider's protection against repeated login
failures. If the provider limits normal logins, the check interval must be increased.

**Storage**: Configuration and the encrypted PDF come from a Secret, mounted read-only as a directory
so that updates reach the running pod. State and events are on a `ReadWriteOnce`
PersistentVolumeClaim. A file lock coordinates the loop with commands run in the same pod.

**Kustomize**: `deploy/base` holds the Deployment and volume claim. The user copies
`deploy/overlays/example` to set the namespace, image and storage. Its `secretGenerator` builds the
`simple-dms` Secret from `config.toml`, `final.pdf` and `final.check`. These source files are ignored by Git; users
who deploy from Git must encrypt the Secret, for example with SOPS or Sealed Secrets.

`seal` runs on the user's computer, so the plaintext never reaches the cluster. Kubernetes Secrets are
not necessarily encrypted in the cluster's database; the README must recommend enabling encryption
at rest and restricting access to the namespace.

**Alternatives considered**: a CronJob every minute that checks twice (two scheduling mechanisms for
the same job); IMAP IDLE for immediate notification (`imaplib` supports it only in recent Python
versions, and deadlines still need a loop); a Helm chart (the user uses Kustomize); storing state in
a ConfigMap (requires Kubernetes API access).

## R3. Mail access

**Decision**: `imaplib` over TLS, and `smtplib` with implicit TLS or STARTTLS, authenticated by
password or app password. Certificates are always verified.

**Rationale**: The standard library is sufficient. Google's documentation describes app passwords
as the exception to its removal of password access. For Microsoft accounts, the sources found
conflict on dates but agree that password access is being removed, so they should be considered
unsupported. This must be rechecked when the user documentation is written.

**Alternatives considered**: OAuth2 (provider-specific registration, token renewal that can fail
unattended, and more dependencies). It can be specified later if needed.

## R4. Recognizing a proof of life

**Decision**: At each check, open the configured folders read-only and examine emails received since
the later of arming and the last proof of life. For each email:

1. Reject it if it is automatic: `Auto-Submitted` other than `no`, an empty `Return-Path`, a
   `multipart/report` type, or an automatic-reply `Precedence` or `X-Autoreply` header.
2. Require exactly one `From` address, equal to the monitored person's, ignoring case.
3. Look for the secret in the decoded text and HTML parts, after Unicode normalization and removal
   of all whitespace. The comparison is case-sensitive.
4. Use the server's reception time (`INTERNALDATE`), never the `Date` header, which the sender
   controls. A time in the future is limited to the current time.

The latest valid reception time is kept, and the deadline can only move later. The same email can
therefore be examined again without effect, so no list of processed emails is needed.

**Rationale**: The junk folder is read by default because a proof of life lost there could cause a
wrongful final send. At most the first 1 MiB of each email is read, to limit memory use.

**Alternatives considered**: relying on the "unread" flag (changed by other mail clients); storing
processed identifiers (more state for the same result); requiring DKIM (not consistently exposed,
and the secret already provides the check).

## R5. State and interruptions

**Decision**: One JSON file, written to a temporary file, flushed to disk and renamed. An exclusive
lock covers each command that changes state. Each recipient's status is saved before and after its
send.

**Rationale**: A crash leaves either the old or the new state, never a partial one. A send that was
started but not confirmed is repeated, as required by the spec.

**Alternatives considered**: SQLite (unnecessary for one record).

## R6. Translations

**Decision**: Standard `gettext` catalogs. Compiled files are committed, and a test checks that they
match their sources. Times are shown as ISO 8601 with their UTC offset.

**Rationale**: No runtime dependency, plural rules for every language, automatic English fallback
and a format translators know. ISO dates avoid a localization library. The container uses UTC, so
the displayed time zone is a setting.

**Alternatives considered**: JSON files (no plural rules or translation tools); Babel at runtime
(an extra dependency only for date formatting).

## R7. Clock errors

**Decision**: If the current time is earlier than the last recorded check, report an error and send
nothing. A clock that jumps forward cannot be detected reliably, so time synchronization on the
cluster nodes is a documented requirement.

**Residual risk**: A forward jump after an alert could shorten the notice period.

## R8. Recipient dry run

**Decision**: The passphrase is stored in `config.toml`, inside the Kubernetes Secret, as decided by
the user on 2026-12-23. When a check finds a valid proof of life whose subject equals the configured
dry-run subject (ignoring case and surrounding spaces), it uses the verification file (R9) to
check that the passphrase matches `final.pdf`. It then creates one test PDF per recipient with the same function and settings as
`seal`, and sends the monitored person a report. Codes come from Python's `secrets` module and are not
stored.

**Rationale**:

- The request contains the proof-of-life secret, not the passphrase, which never travels by email.
- Requiring an exact subject means that replies to alerts cannot start a dry run by accident.
- The reception time of the latest handled request is saved before sending. A crash can lose a test,
  which the user can request again, but cannot repeat it at every check.
- The `dry-run` command provides the same function from the command line, as the constitution
  requires, and is available before the switch is first armed.

The explanation inside the PDF uses the recipient's language, or English if the PDF cannot display it
correctly, for example when no Japanese font was supplied. The email's text is always in their language.

**Consequence**: The Secret holds both the encrypted PDF and its passphrase. The encryption still
protects the message in recipients' mailboxes and in transit, but no longer from someone who can read
the Secret.

**Limits**: The test does not prove that the recipient will still have the passphrase later, so it is
worth repeating from time to time.

**Alternatives considered**: preparing test PDFs during `seal` without storing the passphrase
(protects the message from cluster administrators, but needs a limited stock of codes); sending the
passphrase in the request (leaves it readable in two mailboxes).

## R9. Checking the passphrase without a PDF reader

**Decision**: `seal` also writes `final.check`, a small JSON file containing a random salt, the
`scrypt` parameters and an HMAC-SHA256 of `final.pdf`. The HMAC key is derived from the passphrase with
`scrypt`. `arm`, `dry-run` and the final delivery recompute the HMAC and compare it in constant time.

**Rationale**: It detects a changed passphrase, a replaced or damaged PDF, and mismatched files, using
only `hashlib` and `hmac`. That avoids a runtime dependency on a PDF reader. These are standard
building blocks used as intended, not custom cryptography. `scrypt` is slower to attack than the PDF's
own key derivation, so the file does not make the passphrase easier to guess.

**Limit**: It proves that the passphrase is the one used by `seal`, not that the PDF opens. Automated
tests cover this by opening generated PDFs with `pypdf`, a development-only dependency.

**During final delivery**: A mismatch blocks the send, is logged and is reported to the monitored
person, because recipients could not read the file.

**Alternatives considered**: `pypdf` at runtime (one more dependency); no check (a mistake would be
discovered only by the recipients).
