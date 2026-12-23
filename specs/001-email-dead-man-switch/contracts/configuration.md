# Contract: Configuration and Files

| File | Location in the pod | Provided by |
|------|---------------------|-------------|
| `config.toml`, `final.pdf`, `final.check` | `/etc/simple-dms/` | Secret `simple-dms`, read-only, mode `0440` |
| `state.json`, `events.jsonl`, `lock` | `/var/lib/simple-dms/` | PersistentVolumeClaim, mode `0600` |

On the user's computer, `init` and `seal` read and write these same files in the
directory given by `SIMPLE_DMS_CONFIG_DIR`.

`SIMPLE_DMS_CONFIG_DIR` and `SIMPLE_DMS_STATE_DIR` change these locations. The namespace, image,
storage class and storage size are set in the user's Kustomize overlay.

## Example

```toml
[service_account]
address = "switch@example.org"
username = "switch@example.org"
password = "app-password"
imap_host = "imap.example.org"
imap_port = 993
smtp_host = "smtp.example.org"
smtp_port = 465
smtp_security = "tls"            # "tls" or "starttls"
folders = ["INBOX"]              # the junk folder is added automatically when the server declares it

[monitored_person]
name = "Alex"
address = "alex@example.org"
language = "fr"
timezone = "Europe/Paris"        # used to display times; default "UTC"
secret = "a phrase only Alex knows"

[[recipients]]
address = "sam@example.org"
language = "de"

[timing]
countdown = "14d"
alerts = ["5d", "4d", "3d", "2d", "1d"]
minimum_notice = "24h"
check_interval = "30s"
retry_interval = "5m"            # wait after a failed read or send
mailbox_warning_interval = "24h"

[final]
passphrase = "the passphrase given to recipients"
extra_fonts = []                 # needed for Chinese, Japanese or Korean messages

[dry_run]
subject = "simple-dms dry run"   # default
```

The `[timing]` values shown are the defaults, and each can be omitted.

## Rules

- Durations are a positive whole number followed by `s`, `m`, `h` or `d`. A day is exactly 24 hours.
- `alerts` contains at least one unique value, each shorter than `countdown`.
- `minimum_notice`, `check_interval` and `retry_interval` are shorter than `countdown`.
- `timezone` is a valid IANA time zone name.
- `secret` has at least 12 characters, not counting spaces.
- `passphrase` has 16 to 127 printable ASCII characters and differs from `secret`. After changing it,
  run `seal` again.
- `dry_run.subject` is not empty.
- There is at least one recipient, and recipient addresses are unique.
- The service account's address differs from the monitored person's and all recipients' addresses.
- Languages: `en`, `fr`, `es`, `de`, `it`, `pt`, `nl`, `pl`, `cs`, `ro`, `sv`, `da`, `el`, `uk`,
  `tr`, `zh_CN`, `ja`, `ko`. The default is `en`.
- Unknown keys are errors, so that a typing mistake is not silently ignored.

## When changes apply

Changes in `[timing]` apply when the switch is armed again. Other changes apply at the next check,
once Kubernetes has updated the Secret in the pod, which can take a minute or two.
If the file becomes invalid while armed, nothing is sent and the error appears in `status`.

Before a valid configuration exists, command output uses the system language if supported, and
English otherwise.
