# Contract: Command Line

> **SECRET_1**: proof-of-life secret. **SECRET_2**: PDF passphrase. **SECRET_3**: service account
> password. **K8S_1**: Kubernetes Secret supplied by the user. **K8S_2**: last valid copy of K8S_1,
> saved by the tool. Details in [spec.md](../spec.md#names-of-the-secrets).

Program: `simple-dms`. Results go to stdout and errors to stderr, including error events written by
`run` and `check`. No command accepts SECRET_1, SECRET_2 or SECRET_3 as an argument.

| Command | Behavior |
|---------|----------|
| `init` | Creates the overlay directory's content: a commented `config.toml`, `kustomization.yaml` with the image tag of the running version, and the manifests in `base/`. The files are readable only by their owner. Creates only what is missing, `base/` being created whole or not at all, and never changes what exists: it says what it kept, and fails with exit code 1 if there was nothing to create. Run on the user's computer. |
| `seal FILE [--output PDF]` | Reads the final message from a UTF-8 file. Asks for SECRET_2 twice without displaying it, encrypts the message and writes the PDF (`final.pdf` by default) and its verification file (`final.check`). Refuses characters that the PDF cannot display correctly, and lists them. Refuses if the PDF is larger than 700 KiB, or if SECRET_2 breaks a rule of [configuration.md](./configuration.md#rules). Run on the user's computer. |
| `arm` | Validates everything, tests reading and sending, makes it the active configuration, creates the state if needed and starts a countdown. If already armed, asks for confirmation, then restarts the countdown with the current settings. Also ends a clock error, after showing both times and asking for confirmation, and leaves the `failed` state. |
| `disarm` | Cancels all pending sends. The loop continues but does nothing. |
| `status [--json]` | Shows everything in the status reply of [emails.md](./emails.md): state, time remaining, deadline, last proof of life, next alert, last successful mailbox reading and current errors. Also shows the timing in effect, earliest final send, delivery to each recipient, whether the latest configuration was rejected and, after refused logins, their number and the time of the next attempt. If the switch is `failed`, says so first, with the reason and what to do. Does not change the countdown. |
| `run` | Repeats checks at the configured interval until stopped. This is the container's default command. On a termination signal, finishes the current send, then exits. |
| `check` | Runs one check. Safe to run by hand. |
| `dry-run [--send]` | For the monitored person. Displays every scheduled alert and each recipient's final email, with the dates of the current countdown. If no countdown is running or no state is available, as on the user's computer, writes an error message to stderr, such as "No dates: the switch has never been armed", and shows it in the emails in place of the dates. This does not prevent the dry run, which still returns 0. With `--send`, also sends them all to the monitored person, marked as a test. Never contacts recipients or changes the countdown. |
| `rehearse [--recipient ADDRESS]` | For the recipients: recipient rehearsal. Asks for SECRET_2 without displaying it and checks it against `final.pdf` using `final.check`. After confirmation, sends an encrypted test PDF to every recipient, or only to the one given, and displays the code, which is the same for all, and the result for each recipient. Needs no state and does not change the countdown. This is the only way to start one. Run on the user's computer; refused in the pod before asking for SECRET_2, like `seal`. |

### Where to run each command

The same image runs in two places:

| | On the user's computer | In the pod |
|---|---|---|
| **Purpose** | Prepare the files that Kustomize deploys, and test them with the recipients | Control the switch that is running |
| **Commands** | `init`, `seal`, `rehearse` | `arm`, `disarm`, `status`, `check` |
| **Started with** | Podman or Docker, without Kubernetes | `kubectl exec` |
| **Needs** | The readable message or SECRET_2, which never enter the cluster | The state, which is in the cluster |

`dry-run` works in both places.

**1. On the computer**, `init` and `seal` create the files of the Kustomize overlay: `init` creates
`config.toml`, which the user completes, `kustomization.yaml` and `base/`, and `seal` creates
`final.pdf` and `final.check`. Run them from the overlay directory, so
that the files are created in the right place:

```bash
podman run --rm -it --userns=keep-id -v "$PWD:/etc/simple-dms" IMAGE init
podman run --rm -it --userns=keep-id -v "$PWD:/etc/simple-dms" -v "$HOME/message.txt:/message.txt:ro" \
  IMAGE seal /message.txt
```

The readable message stays outside the overlay directory, so that it cannot be deployed or
committed with it.

**2. Deployment**: Kustomize stores the three files in K8S_1 and starts the pod:

```bash
kubectl apply --server-side -k .
```

**3. In the pod**, the command runs in the cluster:

```bash
kubectl exec -it deploy/simple-dms -- simple-dms arm
```

With `kubectl exec`, everything typed is sent to the cluster. This is why `seal` and `rehearse`
refuse to run in the pod.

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

When the switch is `failed`, `check` returns 3 and `status` returns 0. If no configuration can be
read, `status` shows the settings as unavailable, in the system language if supported, or in
English.

A recipient rehearsal returns 1 if any send fails, and 3 if `final.pdf` or `final.check` is
missing, SECRET_2 does not match them, there is no terminal, the command runs in a pod, no
recipient is configured, or `ADDRESS` is not one of them.

Before the first arming, `status` says that no state is stored, either because the switch has never
been armed or because its state was lost, shows whether the configuration is valid, and returns 4.
With `--json`, `status` is then null.

Without recipients, `dry-run` shows only the alerts and says that no recipient
is configured. `status` says so too.

## `arm` refuses when

- the configuration is invalid (see [configuration.md](./configuration.md));
- no recipient is configured;
- no sealed message exists, or it does not match the checksum in `final.check`;
- reading any configured folder or authenticating for sending fails;
- SECRET_1 or SECRET_3 appears in text that would be sent unencrypted;
- the state directory is not writable;
- a configuration or state file is accessible to users outside its owner and group.

It warns, without refusing:

- if the first alert is so late that the minimum notice would delay the final email beyond the
  deadline;
- if only `INBOX` is read, because the mail server does not identify its junk folder. It then lists
  the other folders, to add the right one to `folders`. `status` repeats this warning, without the
  list.

## `status --json`

Stable keys: `status`, `status_reason`, `armed_at`, `last_proof_at`, `deadline`,
`remaining_seconds`, `next_alert_at`, `earliest_final_at`, `last_check_at`,
`last_mailbox_success_at`, `timing`, `config_rejected`, `recipient_count`, `deliveries`,
`last_errors`, `login_refusals`, `retry_login_at`. Keys are not translated.
