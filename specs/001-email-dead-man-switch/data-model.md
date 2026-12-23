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
| `status` | enum | `disarmed`, `armed`, `delivering`, `delivered` |
| `status_reason` | text or null | Why the status last changed |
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
| `retry_mailbox_at` | time or null | After a failure, when the mailbox may be read again |
| `retry_sending_at` | time or null | After a failure, when sending may be tried again |
| `last_check_at` | time or null | Last check, successful or not |
| `last_mailbox_success_at` | time or null | Last successful mailbox reading |
| `last_errors` | object | Latest unresolved error for `config`, `mailbox`, `sending` and `clock` |
| `deliveries` | list of Delivery | One entry per recipient, created when delivery starts |

**Delivery**: `address`, `status` (`pending`, `sending`, `sent`), `attempts`, `sent_at`,
`last_error`.

### Validation

- A missing file, unknown version or inconsistent field is an error. The tool sends nothing. Only
  `arm` can create the state, after confirmation if the file is missing.
- `armed`, `delivering` and `delivered` require `armed_at`, `config_digest`,
  `countdown_started_at` and `deadline`.
- `deadline` can only move later during an armed period, except when the configuration
  changes.

## Sealed message (`final.pdf`)

The encrypted PDF, created on the user's computer and supplied through K8S_1. Replacing it while
armed is allowed and takes effect on the next final send. It comes with `final.check`, which lets
the pod detect a damaged PDF, and lets the user's computer check that it matches SECRET_2 (see
[R9](./research.md#r9-checking-the-encrypted-message)).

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
   exists but cannot be read, a configuration without recipients is invalid.
2. If valid, set `active_digest`, use them immediately, save them in K8S_2 and send the
   confirmation.
3. If invalid, or if the mail server rejects the login, keep the previous files from K8S_2, log
   `config_error` and send the error using that configuration.
4. After a temporary network failure, keep the previous files and try again after the retry
   interval.

`disarm` clears `rejected_digest`, so that files rejected only because they have no recipient are
validated again at the next check.

If saving to K8S_2 fails, checks continue with the valid files from K8S_1, the error is logged and
shown by `status`, and saving is retried after the retry interval. Files read from K8S_1 or K8S_2
are used only if they match `active_digest`; if neither matches, it is an error and nothing is sent.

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
repetitions of the same error, which would otherwise fill the volume at one check every 30 seconds.

`rehearse --recipients` and `--recipient` run on the user's computer, so they write their events
only to stderr.

One JSON object per line: `time`, `level`, `event`, and optional `email_role`, `recipient`,
`attempt`, `error`, `reason`, `folder`, `uid` and `deadline`. An `email_rejected` event has only a
fixed `reason`, `folder` and `uid`, and nothing copied from the email.

Events: `armed`, `disarmed`, `check_started`, `check_finished`, `proof_accepted`,
`confirmation_sent`, `email_rejected`, `alert_sent`, `mailbox_failed`, `warning_sent`,
`final_started`, `final_sent`, `final_cancelled`, `rehearsal_sent`, `rehearsal_refused`,
`status_sent`, `config_applied`, `config_error`, `send_failed`, `state_error`,
`clock_error`.

SECRET_1, SECRET_2, SECRET_3, rehearsal codes and email contents are never recorded. Errors returned
by a mail server are redacted before being logged.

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
```

A new countdown clears `alerts_sent` and `first_alert_at`.

## Decision for one check

1. Take the lock. If the mounted files have changed, process them as described in "Active
   configuration". Then load the active configuration and the state. On error, record it and stop.
2. Stop if the clock is earlier than `last_check_at`.
3. If the status is `disarmed` or `delivered`, read the new emails, unless waiting for
   `retry_mailbox_at`. Only status requests are handled; proofs of life are
   logged as rejected because the switch is not armed. Then do step 7, save the state and stop.
4. Unless waiting for `retry_mailbox_at`, read the new emails (see
   [R4](./research.md#r4-recognizing-a-proof-of-life)) and apply any valid proof of life, setting
   `pending_confirmation_at` if the switch is still armed. If one is a new status request, add it
   to `handled_requests` and set `pending_status_at`; it is applied as a proof of life only if the
   deadline has passed or the status is `delivering`. Save the state, including
   `mailbox_positions`, in the same write.
5. If reading failed, set `retry_mailbox_at` and send a warning if the warning interval has passed.
6. If `pending_confirmation_at` is set and sending is not suspended, send the confirmation, then
   clear it. If sending fails, it stays set and `retry_sending_at` is set.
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
the final delivery clear `pending_confirmation_at`.
