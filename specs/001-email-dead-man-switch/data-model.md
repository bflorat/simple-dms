# Data Model: Email Dead Man's Switch

All times are stored in UTC as ISO 8601. Configuration fields are defined in
[contracts/configuration.md](./contracts/configuration.md).

## State (`state.json`)

| Field | Type | Meaning |
|-------|------|---------|
| `version` | integer | State format version |
| `status` | enum | `disarmed`, `armed`, `delivering`, `delivered` |
| `status_reason` | text or null | Why the status last changed |
| `armed_at` | time or null | When the switch was armed |
| `timing` | object or null | Timing values copied when arming |
| `last_proof_at` | time or null | Reception time of the latest valid proof of life |
| `deadline` | time or null | Later of `armed_at` and `last_proof_at`, plus the countdown |
| `alerts_sent` | list of durations | Alert offsets already handled in this countdown |
| `first_alert_at` | time or null | When this countdown's first alert was accepted for delivery |
| `last_mailbox_warning_at` | time or null | When the last mailbox warning was accepted |
| `last_message_error_at` | time or null | When the monitored person was last warned that the final message does not match the passphrase |
| `last_dry_run_request_at` | time or null | Reception time of the latest dry-run request handled |
| `retry_mailbox_at` | time or null | After a failure, when the mailbox may be read again |
| `retry_sending_at` | time or null | After a failure, when sending may be tried again |
| `last_check_at` | time or null | Last check, successful or not |
| `last_mailbox_success_at` | time or null | Last successful mailbox reading |
| `last_errors` | object | Latest unresolved error for `config`, `mailbox`, `sending`, `message` and `clock` |
| `deliveries` | list of Delivery | One entry per recipient, created when delivery starts |

**Delivery**: `address`, `status` (`pending`, `sending`, `sent`), `attempts`, `sent_at`,
`last_error`.

### Validation

- A missing file, unknown version or inconsistent field is an error. The tool sends nothing. Only
  `arm` can create the state, after confirmation if the file is missing.
- `armed`, `delivering` and `delivered` require `armed_at`, `timing` and `deadline`.
- `deadline` can only move later during an armed period.

## Sealed message (`final.pdf`)

The encrypted PDF, created on the user's computer and supplied through the Secret. Replacing it while
armed is allowed and takes effect on the next final send. It comes with `final.check`, which ties it
to the configured passphrase (see [R9](./research.md#r9-checking-the-passphrase-without-a-pdf-reader)).

## Event (`events.jsonl`)

`run` and `check` write every event to stdout, so that the cluster can collect it. The file on the
persistent volume omits `check_started`, `check_finished` and repetitions of the same error, which
would otherwise fill the volume at one check every 30 seconds.
One JSON object per line: `time`, `level`, `event`, and optional `email_role`, `recipient`,
`attempt`, `error` and `deadline`.

Events: `armed`, `disarmed`, `check_started`, `check_finished`, `proof_accepted`,
`email_rejected`, `alert_sent`, `mailbox_failed`, `warning_sent`, `final_started`, `final_sent`,
`final_cancelled`, `dry_run_sent`, `send_failed`, `state_error`, `clock_error`.

The secret, credentials, passphrase, dry-run codes and email contents are never recorded. Errors
returned by a mail server are redacted before being logged. An `email_rejected` event is written only for emails
received since the last successful mailbox reading, so it is not repeated at every check.

## State transitions

```text
disarmed   -- arm ----------------------------------> armed
armed      -- valid proof of life ------------------> armed (new countdown)
armed      -- final conditions met -----------------> delivering
delivering -- all recipients sent ------------------> delivered
delivering -- valid proof of life ------------------> disarmed (remaining sends cancelled)
armed, delivering -- disarm ------------------------> disarmed
delivered  -- arm ----------------------------------> armed
```

A new countdown clears `alerts_sent` and `first_alert_at`.

## Decision for one check

1. Take the lock, then load the configuration and state. On error, record it and stop.
2. Stop if the clock is earlier than `last_check_at`.
3. Stop if the status is `disarmed` or `delivered`.
4. Unless waiting for `retry_mailbox_at`, read the mailbox and apply any valid proof of life. If armed and a new dry-run request is among
   them, save it as handled, then send the dry run and its report. A failure here never blocks the
   following steps.
5. If reading failed, set `retry_mailbox_at` and send a warning if the warning interval has passed.
6. If armed and one or more alerts are due, send one alert and mark them all as handled. If sending
   fails, none is marked. Any failed send sets `retry_sending_at`, and no email is sent before that time.
7. Start or continue the final delivery only if **all** of these are true:
   - the mailbox was read successfully in this check;
   - `final.check` matches the PDF and the configured passphrase;
   - the current time is at or after `deadline`;
   - the current time is at or after `first_alert_at` plus the minimum notice;
   - no valid proof of life moved the deadline.
8. Save the state and log the result.
