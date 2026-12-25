# Data Model: Email Dead Man's Switch

> **SECRET_1**: proof-of-life secret. **SECRET_2**: PDF passphrase. **SECRET_3**: service account
> password. **K8S_1**: Kubernetes Secret supplied by the user. **K8S_2**: last valid copy of K8S_1,
> saved by the tool. Details in [spec.md](./spec.md#names-of-the-secrets).

This document describes the data that simple-dms reads and writes. There is no database, only a few
small files.

| Data | File | Written by | Stored in | Purpose |
|------|------|------------|-----------|---------|
| Configuration | `config.toml`, `final.pdf`, `final.check` | User | K8S_1 | What the user decides: addresses, durations, recipients, SECRET_1, SECRET_3 and the encrypted message |
| Last valid configuration | Same files | simple-dms | K8S_2 | Used when a new configuration is invalid |
| State | `state.json` | simple-dms | Persistent volume | What the tool must remember between checks: armed or not, deadline, last proof of life, alerts and final emails already sent |
| Configuration digests | `active.json` | simple-dms | Persistent volume | Detects a configuration change |
| Event log | `events.jsonl` | simple-dms | Persistent volume | History of what happened |

**`state.json` is not a configuration file**: the user never edits it. It is created by the first
`arm`, and lets the tool resume where it was after a restart. If it is lost or damaged, nothing is
sent and the switch must be armed again. The files on the persistent volume contain no secret.

All times are stored in UTC as ISO 8601. Configuration fields are defined in
[contracts/configuration.md](./contracts/configuration.md).

## State (`state.json`)

| Field | Type | Meaning |
|-------|------|---------|
| `version` | integer | State format version |
| `status` | enum | `disarmed`, `armed`, `delivering`, `delivered`, `failed` |
| `status_reason` | text or null | Why the status last changed |
| `status_before_failure` | enum or null | Status to return to after `failed`; null in every other status |
| `failed_files_digest` | text or null | Digest of the user's files when the switch became `failed`, missing files included; null in every other status |
| `armed_at` | time or null | When the switch was armed |
| `config_digest` | text or null | Digest of the configuration used for the current countdown, compared with `active_digest` to detect a change |
| `countdown_started_at` | time or null | Latest of arming, last valid proof of life and last configuration change |
| `last_proof_at` | time or null | Reception time of the latest valid proof of life |
| `deadline` | time or null | `countdown_started_at` plus the countdown |
| `alerts_sent` | list of durations | Alert offsets already handled in this countdown |
| `first_alert_at` | time or null | When this countdown's first alert was accepted for delivery |
| `last_mailbox_warning_at` | time or null | When the last mailbox warning was accepted |
| `mailbox_positions` | object | For each folder: its `UIDVALIDITY` and the last UID examined |
| `handled_requests` | list | Identifier (digest of the `Message-ID`, or folder, `UIDVALIDITY` and UID) and reception time of each handled status request, kept for the search period |
| `pending_status_at` | time or null | Reception time of a status request not answered yet |
| `last_status_reply_at` | time or null | When the last status reply was attempted, successfully or not |
| `pending_confirmation_at` | time or null | Reception time of an accepted proof of life whose confirmation has not been sent yet |
| `pending_interruption_at` | time or null | When a proof of life interrupted the final delivery, if the "Delivery interrupted" email has not been sent yet |
| `retry_mailbox_at` | time or null | After a failure other than a refused login, when the mailbox may be read again |
| `retry_sending_at` | time or null | After a failure other than a refused login, when sending may be tried again |
| `login_refusals` | integer, 0 or more | Consecutive checks in which the mail server refused a login |
| `refused_logins` | list | Kinds of login refused and not yet successful again: `reading`, `sending` |
| `retry_login_at` | time or null | After a refused login, when the tool may log in again, for reading or sending |
| `last_check_at` | time or null | Last check, successful or not. Not changed by a check stopped by a clock error, so that the next one detects it too |
| `last_mailbox_success_at` | time or null | Last successful mailbox reading |
| `last_errors` | object | Latest unresolved error for `config`, `mailbox`, `sending` and `clock`, each with the time it was first seen. A different error in the same category replaces the previous one and its time |
| `deliveries` | list of Delivery | One entry per recipient, created when delivery starts and kept until the next arming |

**Delivery**: `address`, `status` (`pending`, `sending`, `sent`), `attempts`, `sent_at`,
`last_error`.

### Validation

- A missing file, unknown version or inconsistent field is an error. The tool sends nothing. Only
  `arm` can create the state, after confirmation if the file is missing.
- `armed`, `delivering` and `delivered` require `armed_at`, `config_digest`,
  `countdown_started_at` and `deadline`.
- `failed` requires `status_reason`, `status_before_failure` and `failed_files_digest`.
- `login_refusals` is 0 if and only if `refused_logins` is empty and `retry_login_at` is null.
- `deadline` can only move later during an armed period, except when the configuration
  changes.

## Sealed message (`final.pdf`)

The encrypted PDF, created on the user's computer and supplied through K8S_1. Replacing it while
armed is allowed and takes effect on the next final send. It comes with `final.check`, which lets
the pod detect a damaged PDF, and lets the user's computer check that it matches SECRET_2 (see
[R9](./research.md#r9-checking-the-encrypted-message)).

`final.check` is a JSON file. Every field is required, and an unknown version is a configuration
error.

| Field | Type | Meaning |
|-------|------|---------|
| `version` | integer | Format version, `1` |
| `pdf_sha256` | hexadecimal text | SHA-256 of `final.pdf`, checked by the pod |
| `salt` | hexadecimal text | Random salt, new each time the message is sealed |
| `scrypt_n`, `scrypt_r`, `scrypt_p` | integers | `scrypt` parameters |
| `pdf_hmac` | hexadecimal text | HMAC-SHA256 of `final.pdf`, with the key derived from SECRET_2 |

## Active configuration (K8S_2)

The last valid `config.toml`, `final.pdf` and `final.check`. The tool saves them in K8S_2, separate
from K8S_1, which the user supplies. Both are mounted read-only; the tool updates K8S_2 through the
Kubernetes API. The persistent volume holds no secret. SECRET_2 is in none of them.

`active.json`, on the persistent volume, contains only digests (SHA-256 hashes) of the three
configuration files. They show whether the files have changed, without revealing their content.

| Field | Type | Meaning |
|-------|------|---------|
| `active_digest` | text or null | Digest of the files in use, whether read from K8S_1 or K8S_2 |
| `rejected_digest` | text or null | Digest of the last rejected files |
| `notified_digest` | text or null | Digest of the last configuration, applied or rejected, for which the monitored person was sent an email. If it differs from the latest one, the email still has to be sent |

When the user's files differ from `active_digest`:

1. Validate them offline, including the checksum of `final.pdf` and the absence of a `passphrase`
   setting, then test reading and sending. If the status is `armed` or `delivering`, or the state
   exists but cannot be read, a configuration without recipients is invalid. When the status is
   `failed`, this rule uses `status_before_failure`.
2. If valid, set `active_digest`, use them immediately, save them in K8S_2 and send the
   confirmation.
3. If invalid, keep the previous files from K8S_2, log `config_error` and send the error using that
   configuration.
4. If the mail server refuses the login, for reading or sending, the switch becomes `failed` (see
   below). Before the first arming, there is no state: set `rejected_digest`, log the error and, if
   a previous configuration exists, try once to send it. Set `notified_digest` even if this fails,
   so that no later check logs in to retry it.
5. After a temporary network failure, keep the previous files and try again after the retry
   interval. The time of this attempt is kept only in memory, including while the status is
   `failed`, so restarting the pod only causes an immediate attempt.

**Failed switch**: the status becomes `failed` when the mail server refuses the login of new files,
or when neither K8S_1 nor K8S_2 provides usable files. The tool writes `status`, `status_reason`,
`status_before_failure`, `failed_files_digest` and the `config` entry of `last_errors`, with the same
reason, in a single write, then logs `switch_failed`.
After a refused login, it also tries once to send the error email using the previous configuration,
and never retries it: `notified_digest` is set even if sending fails. When no files are usable, no
email can be sent.

Kubernetes can take about a minute to show an updated K8S_2 in the pod. The first check that finds
no usable files therefore only records the error in `last_errors` and does nothing else. The switch
becomes `failed` if a later check, at least 2 minutes after the first, finds none either. New files
that are valid offline but could not be tested, because the mail server cannot be reached, are not
unusable: the tool only tries them again.

While the status is `failed`, checks only compare the user's files with `failed_files_digest`. They
do not log in, send anything or write `state.json`, so the pod becomes not ready. If the files
differ, the tool validates them once, including the login:

- if they are valid, a single write restores `status_before_failure` and, if it is `armed`, restarts
  the countdown;
- if the server cannot be reached, the status stays `failed` and the tool tries again after the
  retry interval;
- otherwise, the status stays `failed`, `failed_files_digest`, `status_reason` and the `config` entry
  of `last_errors` are updated, and the error is logged. No new email is sent, even after another refused login.

`arm` also leaves `failed` if all its tests succeed. `disarm` only changes `status_before_failure`
to `disarmed`.

Unless the status is `failed`, `disarm` clears `rejected_digest`, so that files rejected only
because they have no recipient are validated again at the next check.

If saving to K8S_2 fails, checks continue with the valid files from K8S_1, the error is logged and
shown by `status`, and saving is retried after the retry interval. Files read from K8S_1 or K8S_2
are used only if they match `active_digest`; if neither matches, the switch becomes `failed` after
the delay above.

Every setting applies as soon as the new files become active. If `config_digest` differs from
`active_digest` while the switch is `armed`, the tool restarts the countdown in a single state
write: it updates `config_digest`, sets `countdown_started_at` to the current time, recalculates
`deadline`, and clears `alerts_sent` and `first_alert_at`. A new alert and the full minimum notice
are therefore always required before the final email. Because the digest is saved with the new
deadline, an interruption can neither skip nor repeat the restart. A change does not stop a
delivery that has started.

If recipients change while the status is `delivering`, a new recipient receives a `pending`
delivery, a removed one is no longer contacted, and those already `sent` are unchanged.

## Event (`events.jsonl`)

`run` and `check` write information events to stdout and error events to stderr; the cluster
collects both. The file on the persistent volume omits `check_started`, `check_finished` and
repetitions of the same error, which would otherwise fill the volume at one check every few minutes.

`rehearse`, and `dry-run --send` when it runs on the user's computer, write their events only to
stderr.

One JSON object per line: `time`, `level`, `event`, and optional `email_role`, `email_type`,
`recipient`, `attempt`, `error`, `reason`, `folder`, `uid` and `deadline`. `level` is `info` or
`error`. `email_type` is `alert`, `confirmation`, `status`, `warning`, `interruption`,
`config_applied`, `config_error`, `final`, `rehearsal` or `dry_run`. An `email_rejected` event has
only a fixed `reason`, `folder` and `uid`, and nothing copied from the email. `check_finished` has
the `deadline` that the check evaluated, if a countdown is running.

Events: `armed`, `disarmed`, `check_started`, `check_finished`, `proof_accepted`,
`confirmation_sent`, `email_rejected`, `alert_sent`, `mailbox_failed`, `warning_sent`,
`final_started`, `final_sent`, `final_cancelled`, `rehearsal_sent`, `rehearsal_refused`,
`status_sent`, `email_sent`, `config_applied`, `config_error`, `switch_failed`, `send_failed`,
`login_refused`, `state_error`, `clock_error`.

`mailbox_failed`, `login_refused`, `send_failed`, `rehearsal_refused`, `config_error`,
`switch_failed`, `state_error` and `clock_error` have the level `error`; all others have `info`. A
refused login is recorded as `login_refused` in addition to `mailbox_failed` or `send_failed`.

Every attempt to send an email records its result: `send_failed` with its `email_type` and the
error, or a success event. `email_sent` is the success event of the types that have no event of
their own: `interruption`, `config_applied`, `config_error` and `dry_run`. The events
`config_applied` and `config_error` record the change itself, not its email.

SECRET_1, SECRET_2, SECRET_3, rehearsal codes and email contents are never recorded. Errors returned
by a mail server are redacted before being logged, stored, displayed or sent, including SECRET_3 in
the forms in which it is transmitted (escaped or in base64).

## State transitions

```text
disarmed   -- arm ----------------------------------> armed
armed      -- valid proof of life ------------------> armed (new countdown)
armed      -- valid configuration change -----------> armed (new countdown)
armed      -- final conditions met -----------------> delivering
delivering -- all recipients sent ------------------> delivered
delivering -- valid proof of life ------------------> disarmed (remaining sends cancelled)
armed, delivering -- disarm ------------------------> disarmed
delivered  -- arm ----------------------------------> armed
any        -- no usable files, or new login refused -> failed
failed     -- other valid files --------------------> previous status (new countdown if armed)
failed     -- arm ----------------------------------> armed
```

A new countdown clears `alerts_sent` and `first_alert_at`.

## Decision for one check

1. Take the lock and load the state. Before anything else, if the clock is earlier than
   `last_check_at`, record the error once in `last_errors`, leave `last_check_at` unchanged and
   stop. No configuration is applied with a wrong clock, because the new deadline would be too
   early.
2. If the status is `failed` and the user's files match `failed_files_digest`, stop here. If the
   mounted files have changed, process them as described in "Active configuration", then load the
   active configuration. If the switch is or becomes `failed`, stop. If the state cannot be read,
   log the error and stop, without overwriting the file.
3. If the status is `disarmed` or `delivered`, read the new emails, unless waiting (see "Waiting
   after a failure"). Only status requests are handled; proofs of life are logged as rejected
   because the switch is not armed. If reading fails, wait as in step 5, without sending a warning.
   Then do steps 6 and 7, save the state and stop.
4. Unless waiting, read the new emails (see [R4](./research.md#r4-recognizing-a-proof-of-life)) and
   apply any valid proof of life, setting `pending_confirmation_at` if the switch is still armed.
   If the status is `delivering`, cancel the remaining sends, disarm and set
   `pending_interruption_at` instead; steps 8 and 9 then do nothing. If one is a new status
   request, add it to `handled_requests` and set `pending_status_at`; it is applied as a proof of
   life only if the deadline has passed or the status is `delivering`. Save the state, including
   `mailbox_positions`, in the same write.
5. If reading failed, start waiting, and send a warning if the warning interval has passed.
6. If sending is not suspended, send the confirmation if `pending_confirmation_at` is set and the
   "Delivery interrupted" email if `pending_interruption_at` is set, then clear the field. If
   sending fails, it stays set and `retry_sending_at` is set.
7. If `pending_status_at` is set, sending is not suspended and the minimum reply interval has passed
   since `last_status_reply_at`, send the status, then clear it. A failure leaves it set, so that it
   is retried after the minimum reply interval. It never blocks the following steps and does not set
   `retry_sending_at`.
8. If armed and one or more alerts are due, send one alert and mark them all as handled. If sending
   fails, none is marked. Any failed alert, warning or final email sets `retry_sending_at`, and no
   email is sent before that time.
9. Start or continue the final delivery only if **all** of these are true:
   - the mailbox was read successfully in this check;
   - `final.pdf` matches the checksum in `final.check`;
   - the current time is at or after `deadline`;
   - the current time is at or after `first_alert_at` plus the minimum notice;
   - no valid proof of life moved the deadline.
10. Save the state and log the result.

Arming sets `mailbox_positions` to the latest email in each folder. Arming, disarming and starting
the final delivery clear `pending_confirmation_at`. Arming also clears `pending_interruption_at`
and sets `last_check_at` to the current time, which ends a clock error. If the clock is earlier
than `last_check_at`, `arm` first shows both times and asks for confirmation.

### Waiting after a failure

- **Server unreachable or other failure**: `retry_mailbox_at` or `retry_sending_at` is set to the
  current time plus `retry_interval`. Reading and sending wait separately.
- **Login refused**: at the end of the check, add 1 to `login_refusals`, add the kind of login to
  `refused_logins`, and set `retry_login_at` to the current time plus `retry_interval` × 2^(n − 1),
  where n is `login_refusals`, limited to `max_retry_interval`. Until then, no check logs in, for
  reading or sending.
- **When the wait ends**, one check tries normally. It tries each kind of login at most once if it
  is refused, so a refused reading login does not prevent the warning from being sent.
- **Return to normal**: a successful login removes its kind from `refused_logins`. When the list is
  empty, `login_refusals` becomes 0 and `retry_login_at` null. Arming and a new valid configuration
  do the same, because both have just tested reading and sending.

The wait is stored, so restarting the pod does not shorten it. With the default values, attempts are
made after 5, 10, 20, 40, 80, 160 and 320 minutes, then every 6 hours: 10 checks in the first 24
hours, then 4 a day.
