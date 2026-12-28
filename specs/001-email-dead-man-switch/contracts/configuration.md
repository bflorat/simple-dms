# Contract: Configuration and Files

> **SECRET_1**: proof-of-life secret. **SECRET_2**: PDF passphrase. **SECRET_3**: service account
> password. **K8S_1**: Kubernetes Secret supplied by the user. **K8S_2**: last valid copy of K8S_1,
> saved by the tool. Details in [spec.md](../spec.md#names-of-the-secrets).

| File | Location in the pod | Provided by |
|------|---------------------|-------------|
| `config.toml`, `final.pdf`, `final.check` | `/etc/simple-dms/` | K8S_1, read-only, mode `0440` |
| Last valid copy of the same files | `/etc/simple-dms-active/` | K8S_2, read-only, mode `0440`, updated by the tool |
| `state.json`, `events.jsonl`, `lock`, `active.json` | `/var/lib/simple-dms/` | PersistentVolumeClaim, mode `0600`; contains no secret |

On the user's computer, `init`, `seal`, `dry-run` and `rehearse` use these same three files in the
directory given by `SIMPLE_DMS_CONFIG_DIR`.

## SECRET_2

SECRET_2 is in none of these files. Keep it in a password manager or vault. `seal` and recipient
rehearsals ask for it and show nothing while it is typed or pasted. `seal` asks twice, because a
typing error would produce a message that nobody can open. For example, with Podman:

```bash
podman run --rm -it --userns=keep-id -v "$PWD:/etc/simple-dms" \
  -v "$HOME/message.txt:/message.txt:ro" IMAGE seal /message.txt
```

SECRET_2 is never accepted as an argument, setting, file or environment variable, so it cannot be
left in the shell history, the list of processes or the cluster. These commands need a terminal and
are refused without one.

## Locations

`SIMPLE_DMS_CONFIG_DIR`, `SIMPLE_DMS_ACTIVE_DIR` and `SIMPLE_DMS_STATE_DIR` change the directories
above. The namespace, image, storage class and storage size are set in the user's Kustomize overlay.

## Example

```toml
[service_account]
address = "switch@example.org"
username = "switch@example.org"
password = "app-password"        # SECRET_3
imap_host = "imap.example.org"
imap_port = 993
smtp_host = "smtp.example.org"
smtp_port = 465
smtp_security = "tls"            # "tls" or "starttls"
folders = ["INBOX"]              # the junk folder is added if the server identifies it; "arm" says if not

[monitored_person]
name = "Alex"
address = "alex@example.org"
language = "fr"
timezone = "Europe/Paris"        # used to display times; default "UTC"
secret = "blue horse"            # SECRET_1: may be simple, but never SECRET_2

[[recipients]]
address = "sam@example.org"
language = "de"
note = "Die Passphrase liegt im blauen Umschlag."   # optional, sent unencrypted

[timing]
countdown = "14d"
alerts = ["5d", "4d", "3d", "2d", "1d"]
minimum_notice = "24h"
check_interval = "5m"
retry_interval = "5m"            # wait after a failed read or send
max_retry_interval = "6h"        # longest wait after repeated refused logins
mailbox_warning_interval = "24h"
mailbox_search_period = "2d"     # extended automatically after a longer interruption

[final]
subject = "A message from Alex"   # title of the final email; optional, not encrypted
extra_fonts = []                 # needed for Chinese, Japanese or Korean messages

[mailbox]
max_email_size = "5MiB"           # larger emails are ignored; default

[proof_of_life]
subject = "simple-dms OK"         # default; case-insensitive; each word must appear, in any order

[status_request]
subject = "simple-dms status"     # default; case-insensitive; each word must appear, in any order
minimum_reply_interval = "5m"      # default
```

The `[timing]` values shown are the defaults, and each can be omitted.

## Rules

- Durations are a positive whole number followed by `s`, `m`, `h` or `d`. A day is exactly 24 hours.
- `alerts` contains at least one unique value, each shorter than `countdown`.
- `minimum_notice`, `check_interval`, `retry_interval` and `max_retry_interval` are shorter than
  `countdown`. `max_retry_interval` is not shorter than `retry_interval`.
- `max_email_size` is a whole number followed by `KiB` or `MiB`, from `100KiB` to `20MiB`.
- `timezone` is a valid IANA time zone name.
- No setting contains control characters. Only `note` can contain line breaks.
- `username`, `password` (SECRET_3) and server names contain only unaccented characters, because
  Python's mail modules accept no others.
- SECRET_1 (`secret`) has at least 6 characters, not counting spaces, including at least 4 letters.
  It can be simple, for example "blue horse". Digits alone are refused because they could match a
  date, which would block the email that contains it.
- SECRET_1, SECRET_2 and SECRET_3 are refused if they appear in any text that the tool sends, in any
  language, or in user-supplied text such as names, addresses and titles.
- SECRET_2 has 16 to 127 printable ASCII characters, so no accented letters. After changing it, run
  `seal` again.
- SECRET_2 also has at least 8 different characters and at least three of these categories:
  lowercase, uppercase, digits, other characters (including spaces). It does not contain the
  monitored person's name or any configured email address, ignoring case. For example, "Seven green
  boats cross 4 rivers" is accepted. These complexity rules do not apply to SECRET_1 or SECRET_3.
- SECRET_1 and SECRET_2 are different, and neither contains the other, ignoring case and spaces.
- Every rule about SECRET_2 is checked by `seal` and recipient rehearsals, because the pod does not
  know SECRET_2. After changing a title or note, run `seal` again before deploying.
- A `passphrase` setting is a configuration error.
- `final.subject` is optional. It is a single line of 1 to 150 characters, does not contain
  SECRET_1, SECRET_2 or SECRET_3, and is not translated. If omitted, a translated default is used.
- `proof_of_life.subject` and `status_request.subject` contain at least one word and are case-insensitive.
  The second does not contain all the words of the first, ignoring case.
- `[[recipients]]` can be omitted while preparing the configuration. At least one recipient is
  required to arm, and while the switch is `armed` or `delivering`. Recipient addresses are unique.
- `note` is optional for each recipient. It has 1 to 1000 characters, can have several lines, does
  not contain SECRET_1, SECRET_2 or SECRET_3, and is not translated. It is sent unencrypted, so it
  should not make SECRET_2 easy for someone else to find.
- The service account's address differs from the monitored person's and all recipients' addresses.
- Languages: `en`, `fr`, `es`, `de`, `it`, `pt`, `nl`, `pl`, `cs`, `ro`, `sv`, `da`, `el`, `uk`,
  `tr`, `zh_CN`, `ja`, `ko`. The default is `en`.
- Unknown keys are errors, so that a typing mistake is not silently ignored.

## When changes apply

All changes, including those in `[timing]`, apply immediately, without arming again. If the
switch is armed, every valid change also restarts the countdown, whatever the setting. Applying the
Kustomize overlay after any change restarts the pod, which then validates the three deployed files:

- **Valid**: they become the active configuration, and the monitored person receives a confirmation.
- **Invalid**: the previous configuration stays active, the error is logged and shown by `status`,
  and the monitored person receives an error email.
- **Login refused by the mail server**: the switch becomes `failed` and does nothing more: no alert
  and no final email. The tool tries once to warn the monitored person. Correct the password and
  apply the overlay, or run `arm` once the mail provider accepts the login again.
- **No usable files**, neither the new ones nor the last valid copy: the switch also becomes
  `failed`. Only the logs and `status` can say so. Deploy valid files, or correct them and run
  `arm`.

See [data-model.md](../data-model.md#active-configuration-k8s_2).

Before a valid configuration exists, command output uses the system language if supported, and
English otherwise.
