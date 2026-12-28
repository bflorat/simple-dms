# simple-dms

A dead man's switch by email. If you stop giving proof of life, simple-dms sends an encrypted
message to the people you chose. You receive several alerts first, and a simple reply restarts the
countdown.

It runs as one small pod in Kubernetes and is controlled only from the command line.

> **Translations:** except for English and French, they have not been reviewed by fluent speakers yet,
> see [REVIEWS.md](src/simple_dms/locales/REVIEWS.md).

## How it works

1. You write a message and encrypt it on your computer, as a PDF protected by a passphrase that you
   share with your recipients in advance.
2. You deploy the encrypted message and arm the switch. A countdown starts, 14 days by default.
3. During the last 5 days, you receive one alert a day. To restart the countdown, reply to it and
   write your proof-of-life secret in the reply.
4. Without any proof of life, each recipient receives the encrypted message and instructions.

The final email is never sent before the deadline, without an alert followed by a notice period (24
hours by default), or if the mailbox could not be read in the same check.

## The three secrets

| Secret | Purpose | Where to keep it |
|--------|---------|------------------|
| Proof-of-life secret (`monitored_person.secret`) | Proves that an email comes from you. It can be simple, such as "blue horse" | `config.toml`, and your memory |
| Passphrase of the message | Opens the final PDF | Your vault, and your recipients. **Never in the cluster or in a file** |
| Password of the service account (`service_account.password`) | Sends and receives emails | `config.toml` |

For the passphrase, choose several words at random rather than a known quotation. Use a vault that
is backed up. If you lose it, your recipients can still open the current message, but a new message
needs a new passphrase, shared again.

## Requirements

- A mailbox used only by simple-dms, with IMAP and SMTP access by password, see
  [Choosing the mailbox](#choosing-the-mailbox).
- A Kubernetes cluster whose nodes have a synchronized clock.
- Podman or Docker on your computer, and `kubectl`.

### Choosing the mailbox

simple-dms logs in with a password, not with OAuth. Prefer an app password that does not expire: if
it is refused later, the final email stays on hold. On 2026-12-24, the providers' own pages said:

| Provider | Usable? |
|----------|---------|
| Personal Gmail | Yes, with an [app password](https://support.google.com/accounts/answer/185833), which needs 2-Step Verification. **Google revokes it when you change the password of the account.** It can delete accounts [unused for 2 years](https://support.google.com/accounts/answer/12418290) |
| Google account of a company or school | App passwords may not be available: ask its administrator |
| Fastmail | Yes, with an [app password](https://www.fastmail.com/help/articles/360058752854), except on the Basic plan |
| Outlook.com, Hotmail | No: [passwords have been refused since September 2024](https://support.microsoft.com/en-us/office/modern-authentication-methods-now-needed-to-continue-syncing-outlook-email-in-non-microsoft-email-apps-c5d65390-9676-4763-b41f-d7986499a90d) |
| Microsoft 365 | No: [passwords are refused for IMAP](https://learn.microsoft.com/en-us/exchange/clients-and-mobile-in-exchange-online/deprecation-of-basic-authentication-exchange-online) |

These rules change: check them again before you rely on a provider, then once a year. simple-dms has
not been tested with each of them. For any provider:

- Nothing must stop when you do: consider who pays for the mailbox, its domain name and the cluster,
  and until when.
- Do not create filters that move or delete received emails. simple-dms reads the inbox, and the junk
  folder if the mail server identifies it. Otherwise, `arm` and `status` warn you, and `arm` lists the
  other folders: add the junk folder to `folders`, with any other that can receive emails. If one of
  them is later deleted or renamed, the mailbox can no longer be read and the final email stays on
  hold.
- Each check logs in to the mailbox, 288 times a day with the default `check_interval` of 5 minutes.
  If the provider limits logins, increase it, for example to `"15m"`, and adapt the
  [readiness probe](#monitoring).

## Where to run each command

| | On your computer | In the pod |
|---|---|---|
| **Purpose** | Create the files that Kustomize deploys, and test them with your recipients | Control the running switch |
| **Commands** | `init`, `seal`, `rehearse` | `arm`, `disarm`, `status`, `check` |
| **Started with** | Podman or Docker, without Kubernetes | `kubectl exec` |

`dry-run` works in both places, but only the pod knows the dates.

`seal` and `rehearse` ask for the passphrase, so they refuse to run in the pod: what you type with
`kubectl exec` goes through the cluster.

## Installation

The image is published on Docker Hub, for `amd64` only: `docker.io/bflorat/simple-dms:1.3.0`. For
another architecture, or to use your own registry, build it from this repository:

```bash
podman build -f Containerfile -t registry.example.org/simple-dms:1.3.0 .
podman push registry.example.org/simple-dms:1.3.0
```

You do not need this repository to install the published image: it contains the Kubernetes manifests.

### 1. Prepare the files, on your computer

Create a directory outside any public repository, because it will contain secrets. This is **your
overlay directory**: run all the following commands from it.

```bash
mkdir simple-dms-overlay && cd simple-dms-overlay
IMAGE=docker.io/bflorat/simple-dms:1.3.0
podman run --rm -it --userns=keep-id --user "$(id -u):$(id -g)" \
  -v "$PWD:/etc/simple-dms" $IMAGE init
```

With Docker, remove `--userns=keep-id`. If SELinux is enabled, add `:Z` after `/etc/simple-dms`.

`init` creates these files, and never changes one that exists:

| File | Purpose |
|------|---------|
| `config.toml` | The settings of simple-dms. Complete it: its comments explain each setting |
| `kustomization.yaml` | The namespace, image and storage. Change them if needed, for example the image if you built your own |
| `base/` | The Kubernetes manifests. Do not edit them, because an upgrade replaces them: add patches to `kustomization.yaml` instead |

Then write your message in a UTF-8 text
file **outside the overlay directory**, and encrypt it:

```bash
podman run --rm -it --userns=keep-id --user "$(id -u):$(id -g)" \
  -v "$PWD:/etc/simple-dms" -v "$HOME/message.txt:/message.txt:ro" $IMAGE seal /message.txt
```

It asks for the passphrase twice, without displaying it, and creates `final.pdf` and `final.check`.
Open `final.pdf` yourself to check it. The original text is not deleted: keep it in a safe place, or
delete it.

### 2. Deploy

```bash
kubectl create namespace simple-dms
kubectl apply --server-side -k .
```

`--server-side` is needed: a normal `apply` copies the Secret into an annotation that is too small
for it. You receive the email "New configuration in use" if everything is correct.

The pod is not ready until the switch is armed. This is normal.

### 3. Arm

```bash
kubectl -n simple-dms exec -it deploy/simple-dms -- simple-dms arm
```

### 4. Check the emails

Display every alert and each recipient's final email, with their dates:

```bash
kubectl -n simple-dms exec deploy/simple-dms -- simple-dms dry-run
```

Add `--send` to also receive them yourself, marked as a test and with the encrypted message.
Recipients are never contacted, and the countdown does not change.

Before deploying, you can run `dry-run` on your computer in the same way as `init`. It then shows
"No dates" instead of the dates, because the countdown exists only in the pod.

### 5. Test with your recipients

Give the passphrase to your recipients, then check that they can open a message protected by it. On
your computer, from your overlay directory:

```bash
podman run --rm -it --userns=keep-id --user "$(id -u):$(id -g)" \
  -v "$PWD:/etc/simple-dms" $IMAGE rehearse
```

The command asks for the passphrase without displaying it, checks that it is the one of `final.pdf`,
and lists the recipients before contacting them. Add `--recipient sam@example.org` to test only one.

Each recipient receives an email clearly marked as a test, with an encrypted file that contains a
6-digit code. The command displays the same code. **Ask each recipient for it**: whoever finds it has
the passphrase and can open the file. The code is not stored, so write it down.

The final message is not sent and the countdown does not change. Repeat this test from time to time,
for example once a year, and after each change of passphrase.

## Everyday use

**Give proof of life** at any time by replying to an alert, or by sending an email to the service
account from your usual address:

- title: `simple-dms OK` (uppercase or lowercase, `Re:` is accepted);
- text: your proof-of-life secret, without any large attachment.

You receive a confirmation at the next check, 5 minutes later at most. **Without a confirmation,
your proof of life was not accepted.** If you receive one that you did not cause, someone knows your
secret: change it.

**Ask for the status** from any device, with an email from your usual address to the service account:

- title: contains `simple-dms` and `status` (uppercase or lowercase), so `Fwd: Simple-dms status`
  works too. If it also contains `OK`, the email is a proof of life;
- text: your proof-of-life secret.

The reply shows the state of the switch, the time remaining, the next alert and any error. It is
sent only to your configured address, at most every 5 minutes (`minimum_reply_interval`).

A status request does not restart the countdown, with one exception: if the deadline has passed and
the final email has not been sent to everyone yet, it counts as a proof of life. There is no reply
if the switch is `failed`.

**Show the status from the command line**, or cancel everything:

```bash
kubectl -n simple-dms exec deploy/simple-dms -- simple-dms status
kubectl -n simple-dms exec deploy/simple-dms -- simple-dms disarm
```

`status --json` gives the same information to scripts. After `disarm`, use `arm` to start again.

### If the mailbox cannot be read

The final email stays on hold, without a time limit, because a proof of life could be waiting. You
receive a warning, repeated at most once a day (`mailbox_warning_interval`).

- **Server unreachable**: simple-dms tries again every 5 minutes (`retry_interval`).
- **Login refused**: the wait doubles after each refusal, from 5 minutes up to 6 hours
  (`max_retry_interval`), so that your provider does not block the account. Nothing is read or sent
  during the wait. If the password has changed, deploy the new one: this ends the wait at once.

Warnings use the same account, so they can fail too. `status` always shows the errors, the number of
refused logins and the time of the next attempt.

## Changing the configuration

Edit `config.toml`, or run `seal` again for a new message, then run `kubectl apply --server-side -k .`
You do not need to restart the pod yourself: the name of the Secret contains a hash of these files, so
Kubernetes replaces the pod when one of them changes. The new pod tests the new files:

- **Valid**: they are used at once, and you receive an email with the new deadline.
- **Invalid**: the previous configuration stays in use, and you receive the names of the settings to
  correct.
- **Login refused by the mail server**: the switch becomes `failed`. **It does nothing more: no
  alert, no final email.** Correct the password and deploy again, or run `arm` once the mail server
  accepts it again.

**After every change of password, check `status`.** The email about a refused login is sent only
once, with the previous password, so it may never arrive.

**Every valid change restarts the countdown**, and therefore postpones the final email. Do not let
an automated process, such as password rotation, change these files regularly. Applying identical
files changes nothing.

After changing a title or a note, run `seal` again: it checks that they do not contain the
passphrase.

### Delete the previous Secret

Each change creates a new Secret, `simple-dms-` followed by a hash, and Kubernetes keeps the
previous one with its passwords. Once you have received the confirmation email:

```bash
# The Secret in use: keep it
kubectl -n simple-dms get deploy simple-dms \
  -o jsonpath='{.spec.template.spec.volumes[?(@.name=="config")].secret.secretName}{"\n"}'
# All of them
kubectl -n simple-dms get secrets
# Delete a previous one
kubectl -n simple-dms delete secret simple-dms-PREVIOUS
```

Never delete the one in use, or `simple-dms-active`, which holds the last valid configuration.

## Protecting your secrets

- `config.toml`, `final.pdf` and `final.check` are ignored by this repository's `.gitignore`, but not
  by yours. If you deploy from Git, encrypt them, for example with SOPS or Sealed Secrets.
- In the cluster, they are in two Secrets: `simple-dms-...` and `simple-dms-active`. Whoever reads
  them gets your proof-of-life secret, the mailbox password and the encrypted message, but not the
  passphrase. Restrict access to the namespace and enable
  [encryption at rest](https://kubernetes.io/docs/tasks/administer-cluster/encrypt-data/).
- The title of the final email and the notes to recipients are **not** encrypted.
- The passphrase must never be deployed. A `passphrase` setting is refused.

## Monitoring

simple-dms cannot tell you that it is not running. Create an alert in your cluster if the pod is not
ready: it means that no check has been completed for 15 minutes, or that the switch is `failed`. For
example, with Prometheus and kube-state-metrics:

```yaml
- alert: SimpleDmsNotReady
  expr: |
    kube_deployment_status_replicas_available{namespace="simple-dms", deployment="simple-dms"} == 0
    or absent(kube_deployment_status_replicas_available{namespace="simple-dms", deployment="simple-dms"})
  for: 15m
```

Send this alert through something other than the mailbox of simple-dms. It does not work if the whole
cluster is down, so also ask for the status by email from time to time: no reply means that something
is wrong.

If you increase `check_interval`, increase the limit of the readiness probe in your overlay to at
least three times its value.

Events are written as JSON lines to the pod's logs, and to `/var/lib/simple-dms/events.jsonl`.

### Time synchronization

Every decision uses the clock of the node. Keep it synchronized, for example with chrony or
systemd-timesyncd, and create an alert if it is not.

- **Clock set back**: nothing is read or sent until the time of the last check is reached again.
  `status` shows the error.
- **Clock too far ahead**: alerts and the final email leave too early. The notice period is measured
  with the same clock, so it does not protect you from this.

## Backups

| What | Why |
|------|-----|
| Your overlay directory | To deploy again. It contains secrets: encrypt this backup |
| The passphrase, in your vault | To create a new message without sharing a new passphrase |
| The original message, if you want to change it later | It cannot be recovered without the passphrase |
| The persistent volume | It holds the state of the switch, without any secret. If it is lost, **nothing is sent until the switch is armed again** |

**If you lose the volume, do not restore it if you can run `arm` yourself**: arming starts a new full
countdown. A restored state has its old deadline. If that deadline has passed, the final email can
leave at the first check, or be sent a second time. Restoring is useful to a trusted person who
manages your cluster when you no longer can.

## Upgrades

Update simple-dms at least once or twice a year, because its libraries and Python receive security
fixes. The runtime versions are in `uv.lock`.

1. Read the changes of the new version. If you update the libraries yourself, get this repository,
   run `uv lock --upgrade`, then all the [tests](#development).
2. If you build your own image, use a **new tag**, and `--pull` to get the latest Python image.
   Otherwise, check that the new version is on Docker Hub.
3. In your overlay directory, delete `base`, then run `init` with the new image, as during the
   [installation](#1-prepare-the-files-on-your-computer): it creates the new `base` and keeps your
   other files. Change `newTag` in `kustomization.yaml`, then run `kubectl apply --server-side -k .`
4. Run `status`, then `dry-run --send`.

If you installed version 1.1.1 or earlier, `base` was in another directory: also replace `../../base`
with `base` in `kustomization.yaml`, and move any change you made in the old `base` to patches.

An upgrade does not restart the countdown. If the new version cannot use the stored state, it sends
nothing and `status` says so: run `arm`. If it refuses your configuration, `status` lists the
settings to correct. To go back, deploy the previous tag.

## Development

```bash
uv sync
uv run pytest --cov && uv run python tests/check_coverage.py
uv run ruff check && uv run ruff format --check
```

After changing a text, update the catalogs in `src/simple_dms/locales/`, translate the new entries in
each `.po` file, remove their `fuzzy` marks, then compile:

```bash
cd src/simple_dms
uv run pybabel extract -w 100 -k N_ -k E_ -k sent -k sent_plural:1,2 --no-location \
  -o locales/simple_dms.pot .
uv run pybabel update -w 100 -D simple_dms -i locales/simple_dms.pot -d locales
uv run pybabel compile -D simple_dms -d locales
```

The tests fail if a translation is missing or not compiled.

To try the pod without a real mailbox, `tests/integration/run_mail_servers.py` starts local IMAP and
SMTP servers. The design is documented in `specs/001-email-dead-man-switch/`.

## Licenses

simple-dms is distributed under the GNU Affero General Public License, version 3 or (at your option)
any later version, see [LICENSE](LICENSE).

The bundled Noto Sans font is distributed under the SIL Open Font License, see
`src/simple_dms/fonts/OFL.txt`.

The scripts, templates and workflows in `.specify/`, and the commands in `.claude/skills/`, come from
[Spec Kit](https://github.com/github/spec-kit) and are distributed under the MIT License, see
`.specify/LICENSE`.
