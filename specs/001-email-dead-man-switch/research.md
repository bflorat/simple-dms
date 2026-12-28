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
cycle: perform one check, wait for the check interval (5 minutes by default).

**Rationale**: A loop avoids starting almost 300 pods a day, allows an interval shorter than a
minute, which a CronJob does not, and lets the user run commands in the existing pod with `kubectl
exec`. The state holds absolute times, so checks catch up after downtime without special handling.

**Settings**:

| Setting | Value | Reason |
|---------|-------|--------|
| `replicas` | `1` | Two instances could send duplicates |
| `strategy` | `Recreate` | The old pod stops before the new one starts |
| `terminationGracePeriodSeconds` | `60` | Lets a send in progress finish |
| Readiness probe | `state.json` modified within the last 15 minutes | Shows the pod as not ready when checks stop completing or the switch was never armed |
| Service account | Dedicated; may only `get` and `update` K8S_2 | Lets the tool save the last valid configuration |

The container runs as a non-root user with a read-only root filesystem and no added capabilities. An
expected error (mailbox, configuration, state) is logged and the loop continues. An unexpected one
ends the process, and Kubernetes restarts it. Every network operation has a timeout, so a check
cannot block forever.

Every completed check writes `state.json`, even when disarmed, so its age shows whether the tool is
working. The probe uses a standard file command and needs no extra code. Its limit is set in the
overlay and must be at least three times the check interval. A clock error is recorded only once,
so the pod also becomes not ready if it lasts. It does not restart the pod.

**Frequency and failures**: Each check opens a new mailbox connection, which is simple and recovers
from any network problem. After a failed read or send, the tool waits for the retry interval (5
minutes by default).

**Refused logins**: Providers may block an account after repeated refusals. The wait therefore
doubles after each refusal, up to `max_retry_interval` (6 hours by default), as described in
[data-model.md](./data-model.md#waiting-after-a-failure). It covers reading and sending together,
because both use the same account. Any error reply to the login command counts as a refusal, even
one that the server calls temporary. A server that cannot be reached is retried at the normal retry
interval, because no login was refused. Attempts never stop completely: after a temporary problem,
the switch must recover without user action (Constitution Principle V). The only exception is a new
configuration whose login is refused (R10).

**Successful logins**: A check every 5 minutes means 288 logins a day for reading, instead of about
2,900 with the first choice of 30 seconds. The user chose this on 2026-12-23. In return, a
confirmation or status reply can take 5 minutes.

**Storage**: Configuration and the encrypted PDF come from K8S_1, mounted read-only, and the last
valid ones from K8S_2 (R10). State and events are on a `ReadWriteOnce` PersistentVolumeClaim. A file
lock coordinates the loop with commands run in the same pod.

**Kustomize**: The manifests are in the package, in `src/simple_dms/deploy`, so that the image is
enough to install the tool. `init` writes them to the user's overlay directory: `base/` holds the
Deployment and volume claim, and is replaced by an upgrade; `kustomization.yaml` sets the namespace,
image and storage, and belongs to the user. Its `secretGenerator` builds
K8S_1 from `config.toml`, `final.pdf` and `final.check`, and adds a hash of their content to its
name. Any change therefore restarts the pod automatically. The overlay is applied with
`--server-side`, because a normal `kubectl apply` copies the whole Secret into an annotation limited
to 256 KiB. A Secret is itself limited to 1 MiB, so `seal` refuses a PDF larger than 700 KiB. These
source files are ignored by Git; users who deploy from Git must encrypt K8S_1, for example with SOPS
or Sealed Secrets.

**Old Secrets**: Because the name changes with the content, each change creates a new Secret, for
example `simple-dms-b4h8tc`, and Kubernetes keeps the previous one with its SECRET_1, SECRET_3 and
encrypted message. Once the change is confirmed by email, the user deletes the previous Secret.
They must keep the one used by the Deployment and `simple-dms-active` (K8S_2). This is not
automated, because the pod would need permission to list and delete Secrets.

`seal` runs on the user's computer, so neither the plaintext nor SECRET_2 reaches the cluster.
Kubernetes Secrets are not necessarily encrypted in the cluster's database; the README must
recommend enabling encryption at rest and restricting access to the namespace.

**Alternatives considered**: a CronJob (a new pod for each check, and no permanent pod in which to
run commands); stopping after a fixed number of refused logins (a temporary problem would disable
the switch until the user acts); IMAP IDLE for immediate notification (`imaplib` supports it only
in recent Python versions, and deadlines still need a loop); a Helm chart (the user uses
Kustomize); storing state in a ConfigMap (requires Kubernetes API access).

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
2. Ask the server for the size of each email (`RFC822.SIZE`) and its reception time, without
   downloading it. Reject it if it is larger than `mailbox.max_email_size` (5 MiB by default).
   Otherwise, download only the headers. Reject automatic emails: `Auto-Submitted` other than `no`,
   an empty `Return-Path`, a `multipart/report` type, or an automatic-reply `Precedence` or
   `X-Autoreply` header.
3. Require exactly one `From` address, equal to the monitored person's, ignoring case.
4. Use the title to determine the purpose, ignoring case: a proof of life if it contains every
   word of `proof_of_life.subject` (`simple-dms OK` by default), otherwise a status request if it
   contains every word of `status_request.subject` (`simple-dms status` by default), as whole words,
   in any order. Prefixes such as "Re:" and "Fwd:" are therefore accepted. A proof of life comes
   first, because ignoring one could send the final email. Whole words
   prevent "token" from matching "OK". The titles of alerts contain these words, so replies do too.
5. Only then, download the body and look for SECRET_1 in the decoded text and HTML parts, after
   Unicode normalization and removal of all whitespace. The comparison ignores case, because phones
   often capitalize the first letter.
6. Use the server's reception time (`INTERNALDATE`), never the `Date` header, which the sender
   controls. A time in the future is limited to the current time.

The latest valid reception time is kept, and a proof of life can only move the deadline later. The
position in each folder advances only after its emails have been examined, whether accepted or
rejected.

Status requests are recognized by their `Message-ID`, or by folder, `UIDVALIDITY` and
UID if they have none. Reception time is not used for this: with a mail server clock running ahead,
it would make the same request look new at each check.

**Untrusted content**: Anyone can write to the service account, so received emails are treated as
hostile:

| Threat | Protection |
|--------|------------|
| IMAP command injection | Commands contain only dates, numeric UIDs and configured folder names, which are quoted and cannot contain control characters. Nothing from an email is used in a command |
| Header injection in sent emails | No title, address or text from a received email is copied into a sent one. Emails are built with Python's `EmailMessage` and its SMTP policy, which refuses line breaks in headers |
| False log lines or terminal control codes | Rejections are logged with a fixed reason, the folder and the UID, never the title, sender or body. Events are encoded as ASCII-only JSON, which escapes line breaks and terminal codes. Mail server errors are shortened and cleaned before being logged, displayed or emailed |
| Active content in HTML | `html.parser` only extracts text. Scripts, links, images and attachments are ignored, and nothing is downloaded |
| Pattern injection | Titles are compared word by word, without building regular expressions from an email |
| Very large or deeply nested emails | The size is checked before any download. Downloads also request at most that size, in case the announced one is wrong. An email with more than 64 KiB of headers or 100 MIME parts is rejected |
| Very large number of emails | They are downloaded, examined and released one at a time |
| Malformed or wrongly encoded emails | Any parsing error, including excessive nesting, rejects that email only. It counts as examined, so it cannot block the following checks |
| Long or unusual `Message-ID` | Only its SHA-256 digest is stored |

A connection failure is different: the email has not been examined, so it is read again later.

**Rationale**: At one check every few minutes, downloading the same emails each time could exceed a
provider's limits. The search goes further back after a long interruption because a proof of life
missed there could cause a wrongful final send. The junk folder is read for the same reason.

It is recognized only by the `\Junk` attribute of RFC 6154, never by its name, which depends on the
provider and language. Some servers do not send this attribute. `arm` then lists the other folders
and `status` repeats the warning, so that the user adds the right one to `folders` (FR-062).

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

**Decision**: If the current time is earlier than the last recorded check, report an error, send
nothing and apply no configuration change. This compares the node's clock with `last_check_at` and
contacts no time service: the tool must not contact a service the user has not configured. A clock
that jumps forward cannot be detected reliably, so time synchronization on the cluster nodes is a
documented requirement.

**Residual risk**: A forward jump after an alert could shorten the notice period.

## R8. Recipient rehearsal

**Decision**: `rehearse`, for all recipients or for one with `--recipient ADDRESS`, is the only way
to start a recipient rehearsal. It runs on the user's computer, asks for SECRET_2, and sends the
emails directly through the service account. The command uses the verification file (R9) to check
that SECRET_2 matches `final.pdf`, asks for confirmation, creates one test PDF per recipient with
the same function and settings as `seal`, sends them and displays the code. One code is used for
all recipients of a run. It comes from Python's `secrets` module and is not stored.

**Rationale**:

- The user chose the command line only on 2026-12-23. No email can cause recipients to be contacted,
  even if SECRET_1 is known to someone else.
- Nothing has to be remembered between checks, so a crash cannot repeat a test.
- It is available before the switch is first armed.

The explanation inside the PDF uses the recipient's language, or English if the PDF cannot display
it correctly, for example when no Japanese font was supplied. The email's text is always in their
language.

**Consequence**: The computer must reach the mail server and hold `config.toml`, `final.pdf` and
`final.check`. In the pod, the command is refused (R9).

**Limits**: The test does not prove that the recipient will still have SECRET_2 later, so it is
worth repeating from time to time.

**Alternatives considered**: keeping SECRET_2 in K8S_1 to run rehearsals in the pod (whoever
reads the Secret can then read the message; chosen first for rehearsals by email, then dropped with
them); a different code for
each recipient (detects a code passed between recipients, but the user prefers a single one);
starting it by email (removed by the user: needs a special title, request tracking and an emailed
report).

## R9. Checking the encrypted message

**Decision**: SECRET_2 stays in the user's password vault. Commands that need it ask for it. `seal`
also writes `final.check`, a small JSON file with two independent parts:

- the SHA-256 checksum of `final.pdf`, which the pod checks when validating a configuration and
  before the final delivery;
- a random salt, the `scrypt` parameters and an HMAC-SHA256 of `final.pdf`, whose key is derived
  from SECRET_2. `rehearse` uses it, on the user's computer, to check
  that SECRET_2 is the one used by `seal`.

**Rationale**: The pod only sends the PDF, so it does not need SECRET_2. The checksum detects a
damaged PDF or mismatched files, and the HMAC detects a change of SECRET_2, using only `hashlib` and
`hmac`. That avoids a runtime dependency on a PDF reader. These are standard building blocks used as
intended, not custom cryptography. `scrypt` is slower to attack than the PDF's own key derivation,
so the file does not make SECRET_2 easier to guess.

**Providing SECRET_2**: `seal` and recipient rehearsals ask for it with Python's `getpass`, which
displays nothing. It can be pasted from any password manager or vault, and leaves no trace in files,
the shell history, the list of processes or the environment. `seal` asks twice to detect typing
errors, and recipient rehearsals check it against `final.check`. Without a terminal, `getpass` could
display what is typed, so the commands refuse to run.

**Keeping SECRET_2 out of the cluster**: `seal` and recipient rehearsals refuse to run, before
asking for SECRET_2, if `KUBERNETES_SERVICE_HOST` is set, which Kubernetes does in every container.
Nothing in `src/simple_dms/deploy/` refers to it, and a `passphrase` setting is a configuration error.

**Checks moved to the computer**: `seal` and recipient rehearsals check that SECRET_2 does not
appear in titles, notes or other text sent, and does not conflict with SECRET_1 or SECRET_3.

**Limit**: The HMAC proves that SECRET_2 is the one used by `seal`, not that the PDF opens.
Automated tests cover this by opening generated PDFs with `pypdf`, a development-only dependency.

**Alternatives considered**: `pypdf` at runtime (one more dependency); a file on the user's
computer (first choice, but the user prefers a vault); an environment variable (easy to leave in
the shell history or session; replaced by a prompt at the user's request); no check (a mistake
would be discovered only by the recipients).

## R10. Changing the configuration

**Decision**: A change to K8S_1 restarts the pod. At startup, the tool validates the new files. If
they are valid, it saves them in K8S_2. Otherwise it keeps using the files already saved there. The
monitored person is told the result by email.

**Rationale**: A typing mistake must not silently disable the switch. Because the pod restarts, the
last valid configuration must be stored outside its memory. K8S_2 keeps SECRET_1 and SECRET_3 out
of the persistent volume and its backups. The same validation detects a damaged encrypted message
while the user can still correct it.

**Refused login**: If the mail server refuses the login of a new configuration, the tool warns the
user once, stores the status `failed` and does nothing more. The user chose this simple rule on
2026-12-23, instead of retrying the new configuration automatically. The user has just deployed it,
so they are available to correct it. Until they do, the final email cannot be sent.

**No usable files**: If neither K8S_1 nor K8S_2 provides usable files, the switch becomes `failed`
in the same way, also at the user's request. An invalid change alone does not: the last valid copy
stays in use.

**Immediate effect**: All settings, including durations, apply as soon as they are validated.
Every valid change also restarts the countdown from that moment, at the user's request. One rule
for all settings is simpler than treating durations separately, and the new deadline can never be
in the past. The confirmation email shows it, which lets the monitored person notice a mistake.

**Limit**: Anyone, or any automated process, that changes the configuration postpones the final
email. Applying identical files does not, because the change is detected from their content.

**Kubernetes API access**: A pod cannot write to a mounted Secret, so the update is one HTTPS
request made with `urllib` and the pod's service account, with the cluster's certificate verified
and a timeout. The API is used only when the configuration changes: normal checks do not depend on
it. The empty K8S_2 is part of `base/`, because permission to create Secrets cannot be limited
to one name. It is declared without data, so that applying the overlay again does not erase its
content.

**Consequence**: Someone who takes control of the pod could change K8S_2, but no other object in the
cluster.

**Alternatives considered**: keeping the configuration only in memory (lost at restart); a copy on
the persistent volume (spreads secrets to the volume and its backups); reloading without a restart
(the user prefers a restart); stopping on an invalid configuration (disables the switch).

## R11. Status request

**Decision**: An email that meets every proof-of-life condition, including SECRET_1, and whose title
contains every word of `status_request.subject` is answered with the switch's status. It does not reset the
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
