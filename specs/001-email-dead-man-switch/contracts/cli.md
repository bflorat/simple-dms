# Contract: Command Line

> **SECRET_1**: proof-of-life secret. **SECRET_2**: PDF passphrase. **SECRET_3**: service account
> password. **K8S_1**: Kubernetes Secret supplied by the user. **K8S_2**: last valid copy of K8S_1,
> saved by the tool. Details in [spec.md](../spec.md#names-of-the-secrets).

Program: `simple-dms`. Results go to stdout and errors to stderr, including error events written by
`run` and `check`. No command accepts SECRET_1, SECRET_2 or SECRET_3 as an argument.

| Command | Behavior |
|---------|----------|
| `init` | Creates a commented configuration file, readable only by its owner. Never overwrites an existing file. Run on the user's computer. |
| `seal FILE [--output PDF]` | Reads the final message from a UTF-8 file. Asks for SECRET_2 twice without displaying it, encrypts the message and writes the PDF (`final.pdf` by default) and its verification file (`final.check`). Refuses characters that the PDF cannot display correctly, and lists them. Refuses if the PDF is larger than 700 KiB, or if SECRET_2 breaks a rule of [configuration.md](./configuration.md#rules). Run on the user's computer. |
| `arm` | Validates everything, tests reading and sending, makes it the active configuration, creates the state if needed and starts a countdown. If already armed, asks for confirmation, then restarts the countdown with the current settings. |
| `disarm` | Cancels all pending sends. The loop continues but does nothing. |
| `status [--json]` | Shows everything in the status reply of [emails.md](./emails.md): state, time remaining, deadline, last proof of life, next alert, last successful mailbox reading and current errors. Also shows the timing in effect, earliest final send, delivery to each recipient, and whether the latest configuration was rejected. Does not change the countdown. |
| `run` | Repeats checks at the configured interval until stopped. This is the container's default command. On a termination signal, finishes the current send, then exits. |
| `check` | Runs one check. Safe to run by hand. |
| `rehearse [--send]` | Displays every email that would be sent. With `--send`, sends them all to the monitored person, marked as a test. Never contacts recipients or changes the countdown.  |
| `rehearse --recipients` or `rehearse --recipient ADDRESS` | Recipient rehearsal. Asks for SECRET_2 without displaying it and checks it against `final.pdf` using `final.check`. After confirmation, sends an encrypted test PDF to every recipient, or to the one given, and displays the code, which is the same for all, and the result for each recipient. Needs no state and does not change the countdown. This is the only way to start one. Run on the user's computer; refused in the pod before asking for SECRET_2, like `seal`. |

### Where to run each command

| Where | Commands | How |
|-------|----------|-----|
| User's computer | `init`, `seal`, `rehearse --recipients`, `rehearse --recipient` | From the container image, with the configuration directory mounted and a terminal (see [configuration.md](./configuration.md#secret_2)). They need the readable message or SECRET_2, which never enter the cluster |
| Pod | `arm`, `disarm`, `status`, `check` | `kubectl exec -it deploy/simple-dms -- simple-dms COMMAND`. They need the state, which is in the cluster |
| Either | `rehearse`, `rehearse --send` | As above |

`final.pdf` is not uploaded by a command of its own: `kubectl apply --server-side -k OVERLAY` reads
`config.toml`, `final.pdf` and `final.check` from the overlay directory and stores them in K8S_1.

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

A recipient rehearsal returns 1 if any send fails, and 3 if `final.pdf` or `final.check` is
missing, SECRET_2 does not match them, there is no terminal, the command runs in a pod, no
recipient is configured, or `ADDRESS` is not one of them.

Without recipients, `rehearse` shows only the monitored person's emails and says that no recipient
is configured. `status` says so too.

## `arm` refuses when

- the configuration is invalid (see [configuration.md](./configuration.md));
- no recipient is configured;
- no sealed message exists, or it does not match the checksum in `final.check`;
- reading any configured folder or authenticating for sending fails;
- SECRET_1 or SECRET_3 appears in text that would be sent unencrypted;
- the state directory is not writable;
- a configuration or state file is accessible to users outside its owner and group.

It warns, without refusing, if the first alert is so late that the minimum notice would delay the
final email beyond the deadline.

## `status --json`

Stable keys: `status`, `status_reason`, `armed_at`, `last_proof_at`, `deadline`,
`remaining_seconds`, `next_alert_at`, `earliest_final_at`, `last_check_at`,
`last_mailbox_success_at`, `timing`, `config_rejected`, `recipient_count`, `deliveries`,
`last_errors`. Keys are not translated.
