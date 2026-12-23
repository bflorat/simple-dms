# Contract: Command Line

Program: `simple-dms`. Results go to stdout and errors to stderr. No command accepts a secret,
password or passphrase as an argument.

| Command | Behavior |
|---------|----------|
| `init` | Creates a commented configuration file. Never overwrites an existing file. Run on the user's computer. |
| `seal [FILE] [--output PDF]` | Reads the final message from a UTF-8 file, or from stdin if omitted. Encrypts it with the configured passphrase and writes the PDF (`final.pdf` by default) and its verification file (`final.check`). Refuses characters that the PDF cannot display correctly, and lists them. Run on the user's computer. |
| `arm` | Validates everything, tests reading and sending, creates the state if needed and starts a countdown. If already armed, asks for confirmation, then restarts the countdown with the current settings. |
| `disarm` | Cancels all pending sends. The loop continues but does nothing. |
| `status [--json]` | Shows the state, timing in effect, next alert, earliest final send, deliveries, latest errors and pending timing changes. |
| `run` | Repeats checks at the configured interval until stopped. This is the container's default command. On a termination signal, finishes the current send, then exits. |
| `check` | Runs one check. Safe to run by hand. |
| `rehearse [--send]` | Displays every email that would be sent. With `--send`, sends them all to the monitored person, marked as a test. Never contacts recipients or changes the countdown. |
| `dry-run [--recipient ADDRESS]` | Checks the passphrase against `final.pdf` using `final.check`. After confirmation, sends an encrypted test PDF to every recipient, or to the one given, and displays each person's code. Needs no state. Can also be requested by email, see [emails.md](./emails.md#dry-run-request). |

`--help` and `--version` are available. `seal` reminds the user that the original message file, if
any, is not deleted.

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Success, including a check with nothing to do |
| 1 | Operation failed (mailbox, sending, storage) |
| 2 | Invalid command usage |
| 3 | Invalid or missing configuration |
| 4 | Missing, corrupt or inconsistent state, or clock error |
| 5 | The lock was not obtained within 60 seconds |

`run` does not exit on errors 1, 3 and 4: it logs them and continues.

`dry-run` returns 1 if any send fails, and 3 if `final.pdf` or `final.check` is missing or does not match
the passphrase, or `ADDRESS` is not a configured recipient.

## `arm` refuses when

- the configuration is invalid (see [configuration.md](./configuration.md));
- no sealed message exists, or it does not match the configured passphrase;
- reading any configured folder or authenticating for sending fails;
- the secret or passphrase appears in text that would be sent unencrypted;
- the state directory is not writable;
- a configuration or state file is accessible to users outside its owner and group.

It warns, without refusing, if the first alert is so late that the minimum notice would delay the
final email beyond the deadline.

## `status --json`

Stable keys: `status`, `status_reason`, `armed_at`, `last_proof_at`, `deadline`, `next_alert_at`,
`earliest_final_at`, `last_check_at`, `last_mailbox_success_at`, `timing`,
`timing_changes_pending`, `deliveries`, `last_errors`. Keys are not translated.
