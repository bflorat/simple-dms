# Research: Email Dead Man's Switch

> **SECRET_1**: proof-of-life secret. **SECRET_2**: PDF passphrase. **SECRET_3**: service account
> password. **K8S_1**: Kubernetes Secret supplied by the user. **K8S_2**: last valid copy of K8S_1,
> saved by the tool. Details in [spec.md](./spec.md#names-of-the-secrets).

## R1. Final message format

**Decision**: A PDF encrypted with AES-256 (PDF security revision 6), created with `fpdf2` and
attached to the final email.

**Rationale**:

- Recipients may be non-technical (SC-004). Most browsers and PDF readers open a protected PDF and
  ask for SECRET_2, on computers and phones, usually with nothing to install.
- A prototype with fpdf2 2.9.0 produced a revision 6 file. A wrong value of SECRET_2 was rejected,
  the right one opened it, and the plaintext was not found in the file.
- The PDF needs no custom cryptography.

**Consequences**:

- The prototype silently dropped characters missing from its font. Sealing MUST compare the message
  with the fonts' coverage and refuse if anything is missing.
- Without a text-shaping library, scripts that need one (such as Arabic or Hindi) or right-to-left
  layout would be displayed incorrectly. Sealing accepts only Latin, Greek, Cyrillic, Chinese,
  Japanese and Korean characters, digits, punctuation and common symbols. It refuses all others. A
  second prototype without `uharfbuzz` produced a PDF whose Latin, Greek and Cyrillic text could be
  extracted exactly.
- PDF key derivation is much faster to attack than a modern one such as Argon2, so SECRET_2 must be
  strong. The minimum is 16 characters. Only printable ASCII is accepted, which avoids keyboard and
  Unicode normalization differences between devices.
- A Noto font covering Latin, Greek and Cyrillic is bundled. Chinese, Japanese and Korean fonts are
  large, so the user supplies one through `final.extra_fonts`.

**Alternatives considered**:

- **OpenPGP (`gpg --symmetric`)**: strong and simple for the tool, but recipients must install and
  understand specialized software.
- **Encrypted ZIP or 7z**: needs extra software on some systems, and Gmail is reported to block some
  password-protected archives.
- **Self-decrypting HTML page**: HTML attachments resemble phishing and are often blocked, and it
  would require custom code around the cryptography.

## R2. Deployment and scheduling

**Decision**: A Kubernetes Deployment with one replica runs `simple-dms run`, which repeats this
cycle: perform one check, wait for the check interval (30 seconds by default).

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
| Readiness probe | `state.json` modified within the last 10 minutes | Shows the pod as not ready when checks stop completing or the switch was never armed |
| Service account | Dedicated; may only `get` and `update` K8S_2 | Lets the tool save the last valid configuration |

The container runs as a non-root user with a read-only root filesystem and no added capabilities. An
expected error (mailbox, configuration, state) is logged and the loop continues. An unexpected one
ends the process, and Kubernetes restarts it. Every network operation has a timeout, so a check
cannot block forever.

Every completed check writes `state.json`, even when disarmed, so its age shows whether the tool is
working. The probe uses a standard file command and needs no extra code. Its limit is set in the
overlay and must be longer than the check interval. It does not restart the pod.

**Frequency and failures**: Each check opens a new mailbox connection, which is simple and recovers
from any network problem. After a failed read or send, the tool waits for the retry interval (5
minutes by default), so that it does not trigger the provider's protection against repeated login
failures. If the provider limits normal logins, the check interval must be increased.

**Storage**: Configuration and the encrypted PDF come from K8S_1, mounted read-only, and the last
valid ones from K8S_2 (R10). State and events are on a `ReadWriteOnce` PersistentVolumeClaim. A file
lock coordinates the loop with commands run in the same pod.

**Kustomize**: `deploy/base` holds the Deployment and volume claim. The user copies
`deploy/overlays/example` to set the namespace, image and storage. Its `secretGenerator` builds
K8S_1 from `config.toml`, `final.pdf` and `final.check`, and adds a hash of their content to its
name. Any change therefore restarts the pod automatically. These source files are ignored by Git;
users who deploy from Git must encrypt K8S_1, for example with SOPS or Sealed Secrets.

`seal` runs on the user's computer, so the plaintext never reaches the cluster. Kubernetes Secrets
are not necessarily encrypted in the cluster's database; the README must recommend enabling
encryption at rest and restricting access to the namespace.

**Alternatives considered**: a CronJob every minute that checks twice (two scheduling mechanisms for
the same job); IMAP IDLE for immediate notification (`imaplib` supports it only in recent Python
versions, and deadlines still need a loop); a Helm chart (the user uses Kustomize); storing state in
a ConfigMap (requires Kubernetes API access).

## R3. Mail access

**Decision**: `imaplib` over TLS, and `smtplib` with implicit TLS or STARTTLS, authenticated by
password or app password. Certificates are always verified.

**Rationale**: The standard library is sufficient. Google's documentation describes app passwords as
the exception to its removal of password access. For Microsoft accounts, the sources found conflict
on dates but agree that password access is being removed, so they should be considered unsupported.
This must be rechecked when the user documentation is written.

**Alternatives considered**: OAuth2 (provider-specific registration, token renewal that can fail
unattended, and more dependencies). It can be specified later if needed.

## R4. Recognizing a proof of life

**Decision**: At each check, open the configured folders read-only and look only at new emails:

1. Search by date, for emails from any sender received within the search period (2 days by default)
   and after the last UID examined. If the last successful reading is older than the period, or if
   the folder's `UIDVALIDITY` changed, search back to that reading, or to arming if it is later.
2. Download only the headers and reception time. Reject automatic emails: `Auto-Submitted` other
   than `no`, an empty `Return-Path`, a `multipart/report` type, or an automatic-reply `Precedence`
   or `X-Autoreply` header.
3. Require exactly one `From` address, equal to the monitored person's, ignoring case.
4. Use the title to determine the purpose, ignoring case: `rehearsal.subject` or
   `status_request.subject` if it is equal, otherwise a proof of life if it contains every word of
   `proof_of_life.subject` (`simple-dms OK` by default) as whole words, in any order. Whole words
   prevent "token" from matching "OK". The titles of alerts contain these words, so replies do too.
5. Only then, download the body (at most the first 1 MiB) and look for SECRET_1 in the decoded text
   and HTML parts, after Unicode normalization and removal of all whitespace. The comparison ignores
   case, because phones often capitalize the first letter.
6. Use the server's reception time (`INTERNALDATE`), never the `Date` header, which the sender
   controls. A time in the future is limited to the current time.

The latest valid reception time is kept, and a proof of life can only move the deadline later. The
position in each folder advances only after its emails have been examined successfully.

Rehearsal and status requests are recognized by their `Message-ID`, or by folder, `UIDVALIDITY` and
UID if they have none. Reception time is not used for this: with a mail server clock running ahead,
it would make the same request look new at each check.

**Rationale**: At one check every 30 seconds, downloading the same emails each time could exceed a
provider's limits. The search goes further back after a long interruption because a proof of life
missed there could cause a wrongful final send. The junk folder is read for the same reason.

The sender is checked by the tool, not by the server's search, so that every rejected email can be
logged with its reason. The mailbox is dedicated, so few unrelated emails are expected, and only
their headers are downloaded.

**Alternatives considered**: a fixed 2-day limit (would miss a proof of life received during a
longer outage); relying on the "unread" flag (changed by other mail clients); requiring DKIM (not
consistently exposed, and SECRET_1 already provides the check).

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

**Alternatives considered**: JSON files (no plural rules or translation tools); Babel at runtime (an
extra dependency only for date formatting).

## R7. Clock errors

**Decision**: If the current time is earlier than the last recorded check, report an error and send
nothing. A clock that jumps forward cannot be detected reliably, so time synchronization on the
cluster nodes is a documented requirement.

**Residual risk**: A forward jump after an alert could shorten the notice period.

## R8. Recipient rehearsal

**Decision**: SECRET_2 is stored in `config.toml`, inside K8S_1, as decided by the user on
2026-12-23. When a check finds a valid proof of life whose subject equals the configured rehearsal
subject (ignoring case and surrounding spaces), it uses the verification file (R9) to check that
SECRET_2 matches `final.pdf`. It then creates one test PDF per recipient with the same function and
settings as `seal`, and sends the monitored person a report. Codes come from Python's `secrets`
module and are not stored.

**Rationale**:

- The request contains SECRET_1, not SECRET_2, which never travels by email.
- Requiring an exact subject means that replies to alerts cannot start a recipient rehearsal by
  accident.
- The request is saved as handled before sending. A crash can lose a test, which the user can
  request again, but cannot repeat it at every check.
- The `rehearse --recipients` command provides the same function from the command line, as the
  constitution requires, and is available before the switch is first armed.

The explanation inside the PDF uses the recipient's language, or English if the PDF cannot display
it correctly, for example when no Japanese font was supplied. The email's text is always in their
language.

**Consequence**: K8S_1 and K8S_2 each hold both the encrypted PDF and SECRET_2. The encryption still
protects the message in recipients' mailboxes and in transit, but no longer from someone who can
read K8S_1 or K8S_2.

**Limits**: The test does not prove that the recipient will still have SECRET_2 later, so it is
worth repeating from time to time.

**Alternatives considered**: preparing test PDFs during `seal` without storing SECRET_2 (protects
the message from cluster administrators, but needs a limited stock of codes); sending SECRET_2 in
the request (leaves it readable in two mailboxes).

## R9. Checking SECRET_2 without a PDF reader

**Decision**: `seal` also writes `final.check`, a small JSON file containing a random salt, the
`scrypt` parameters and an HMAC-SHA256 of `final.pdf`. The HMAC key is derived from SECRET_2 with
`scrypt`. `arm`, configuration changes, recipient rehearsals and the final delivery recompute the
HMAC and compare it in constant time.

**Rationale**: It detects a change of SECRET_2, a replaced or damaged PDF, and mismatched files,
using only `hashlib` and `hmac`. That avoids a runtime dependency on a PDF reader. These are
standard building blocks used as intended, not custom cryptography. `scrypt` is slower to attack
than the PDF's own key derivation, so the file does not make SECRET_2 easier to guess.

**Limit**: It proves that SECRET_2 is the one used by `seal`, not that the PDF opens. Automated
tests cover this by opening generated PDFs with `pypdf`, a development-only dependency.

**During final delivery**: A mismatch blocks the send, is logged and is reported to the monitored
person, because recipients could not read the file.

**Alternatives considered**: `pypdf` at runtime (one more dependency); no check (a mistake would be
discovered only by the recipients).

## R10. Changing the configuration

**Decision**: A change to K8S_1 restarts the pod. At startup, the tool validates the new files. If
they are valid, it saves them in K8S_2. Otherwise it keeps using the files already saved there. The
monitored person is told the result by email.

**Rationale**: A typing mistake must not silently disable the switch. Because the pod restarts, the
last valid configuration must be stored outside its memory. K8S_2 keeps SECRET_1, SECRET_2 and
SECRET_3 out of the persistent volume and its backups. The same validation detects a value of
SECRET_2 that does not match the final message while the user can still correct it.

**Immediate effect**: All settings, including durations, apply as soon as they are validated.
Shortening a duration by mistake could put the deadline in the past, so every timing change restarts
the alerts and the minimum notice. The confirmation email shows the new deadline, which lets the
monitored person notice the mistake and send a proof of life or correct it.

**Kubernetes API access**: A pod cannot write to a mounted Secret, so the update is one HTTPS
request made with `urllib` and the pod's service account, with the cluster's certificate verified
and a timeout. The API is used only when the configuration changes: normal checks do not depend on
it. The empty K8S_2 is part of `deploy/base`, because permission to create Secrets cannot be limited
to one name. It is declared without data, so that applying the overlay again does not erase its
content.

**Consequence**: Someone who takes control of the pod could change K8S_2, but no other object in the
cluster.

**Alternatives considered**: keeping the configuration only in memory (lost at restart); a copy on
the persistent volume (spreads secrets to the volume and its backups); reloading without a restart
(the user prefers a restart); stopping on an invalid configuration (disables the switch).

## R11. Status request

**Decision**: An email that meets every proof-of-life condition, including SECRET_1, and whose title
equals `status_request.subject` is answered with the switch's status. It does not reset the
countdown, unless the deadline has passed or final delivery has started.

**Rationale**: The user requires SECRET_1 so that a forged sender address is not enough to use this
function. The reply also goes only to the monitored person's configured address. Not resetting keeps
the displayed countdown meaningful. After the deadline, however, ignoring a sign that the person is
alive could cause a wrongful final send, so the request then counts as a proof of life.

**Minimum reply interval** (5 minutes by default): limits the number of replies if SECRET_1 is known
to someone else, so that they cannot exhaust the provider's sending limit and block other emails.

Requests are also answered when the switch is disarmed or has delivered the message, because no
reply could be mistaken for a technical problem. No reply is possible before the first arming, as no
state exists.

**Alternatives considered**: not requiring SECRET_1 (rejected by the user); always resetting the
countdown (the reply would always show a full countdown).
