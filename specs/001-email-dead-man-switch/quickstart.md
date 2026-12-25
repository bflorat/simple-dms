# Quickstart: Validating the Feature

> **SECRET_1**: proof-of-life secret. **SECRET_2**: PDF passphrase. **SECRET_3**: service account
> password. **K8S_1**: Kubernetes Secret supplied by the user. **K8S_2**: last valid copy of K8S_1,
> saved by the tool. Details in [spec.md](./spec.md#names-of-the-secrets).

These scenarios validate the finished feature. Commands and settings are defined in
[contracts/cli.md](./contracts/cli.md) and
[contracts/configuration.md](./contracts/configuration.md).

## Prerequisites

- Python 3.12 or later and `uv`, for the automated tests
- For the real-mail scenario: a container tool such as Docker or Podman, `kubectl`, and a test
  cluster (such as kind) with a default storage class
- A dedicated test mailbox with IMAP, SMTP and an app password, plus two other addresses that **you
  own**

## Automated validation

```bash
uv sync
uv run pytest
uv run python tests/check_coverage.py
```

Expected: coverage is at least 98% overall and 100% for critical modules, branches included, and all
tests pass without contacting an external service. They include a simulated year, an interruption at
every state write, and every text in all 18 languages.

## Real-mail validation

Use only your own addresses.

1. Build the image and make it available to the cluster.
2. Copy `deploy/overlays/example` to `deploy/overlays/test` and set the namespace and image. From
   that directory, run `init` as shown in
   [cli.md](./contracts/cli.md#where-to-run-each-command). Store a test value of SECRET_2 in your
   vault. Edit the configuration with your test addresses and these timings: `countdown = "30m"`,
   `alerts = ["20m", "10m"]`, `minimum_notice = "5m"`, `check_interval = "30s"`,
   `retry_interval = "1m"`, `max_retry_interval = "4m"`, `mailbox_warning_interval = "10m"`.
3. Write a short test message containing accents in `~/message.txt`, outside the overlay. From the
   same directory, run `seal` as shown in [cli.md](./contracts/cli.md#where-to-run-each-command),
   and paste SECRET_2 twice when asked (see
   [configuration.md](./contracts/configuration.md#secret_2)). **Expected**: `final.pdf` and
   `final.check` are created, and a message in Arabic is refused. With two different values, or a
   value that is too short or too simple, the command is refused and lists the rules not met.
4. Deploy, still from the same directory:

   ```bash
   kubectl apply --server-side -k .
   ```

   **Expected**: the pod runs, and its log reports a missing state until the switch is first armed.
5. Run these commands in the pod:

   ```bash
   kubectl exec -it deploy/simple-dms -- simple-dms dry-run --send
   kubectl exec -it deploy/simple-dms -- simple-dms arm
   kubectl exec -it deploy/simple-dms -- simple-dms status
   ```

   **Expected**: test emails reach only the monitored address, with a message instead of dates
   because the switch has never been armed. Then the status is `armed` with a deadline in 30
   minutes.

| Scenario | Action | Expected result |
|----------|--------|-----------------|
| Spontaneous proof of life | Before any alert, send a new email titled `Simple-DMS ok` with SECRET_1 | A confirmation arrives, and the deadline moves to 30 minutes after reception |
| Proof of life | After the first alert, reply with SECRET_1 | The deadline moves to 30 minutes after reception |
| Status request | Send an email titled `SIMPLE-DMS Status` with SECRET_1, then without it, then with it after `disarm` | The first reply shows the countdown and the deadline does not move, the second email gets no reply, and the third reply shows `disarmed` |
| Recipient rehearsal | Run `simple-dms rehearse` on your computer, enter SECRET_2 and confirm | The recipient gets `test.pdf`, its code matches the one displayed, and the deadline is unchanged |
| Unconfirmed recipient rehearsal | Run the same command and refuse | Nothing is sent to the recipient |
| Recipient rehearsal in the pod | Run it with `kubectl exec` | It is refused without asking for SECRET_2 |
| Wrong title | Send SECRET_1 with the title `simple-dms`, then `OK` | The deadline does not move |
| Missing SECRET_1 | Reply without SECRET_1 | The deadline does not move |
| Unreadable mailbox | Block the pod's access to the IMAP server, for example with a NetworkPolicy, and wait past the deadline | One warning per 10 minutes, and no final email |
| Refused login | Revoke the app password, then watch `status` for 15 minutes | The time between attempts goes from 1 to 2, then 4 minutes, and stays there. With a new valid password in `config.toml`, applying the overlay restores access and restarts the countdown |
| New password refused | Put a wrong password in `config.toml`, then apply | One warning email arrives, `status` shows `failed`, no further login is attempted, and the pod becomes not ready within 15 minutes. With the right password, applying the overlay restarts everything |
| Recovery | Restore access | The final email is sent once the notice period has passed |
| Final title | Set `final.subject` before the final email is sent | The recipient's email has exactly that title |
| Decryption | Open `message.pdf` on a computer and a phone | SECRET_2 reveals the exact message |
| Interruption | Arm again, then restart the cluster node | The state is kept and `last_check_at` advances again |
| Valid change | Change a recipient's language and apply the overlay | The pod restarts, the countdown restarts and a confirmation email shows the new deadline |
| Cleanup | List the Secrets, then delete the previous `simple-dms-<hash>` but not the one in use or `simple-dms-active` | The pod keeps running and `status` shows no error |
| Shorter duration | Reduce `countdown`, then apply | A confirmation arrives, and the new deadline is the time of the change plus the new duration |
| Invalid change | Set `countdown = "0d"`, then apply | An error email arrives, and the previous configuration stays in use |
| SECRET_2 deployed by mistake | Add `passphrase` with a fake value to `config.toml`, then apply | An error email arrives, and the previous configuration stays in use. Remove it afterwards |
| Disarm | Run `simple-dms disarm` and wait past the deadline | No email is sent |

## Leak check

Search K8S_1, K8S_2, the persistent volume, the pod logs and the sent emails for SECRET_1,
SECRET_2, SECRET_3 and a distinctive phrase from the message. **Expected**: SECRET_1 and SECRET_3
appear only in the `config.toml` of K8S_1 and K8S_2. SECRET_2 and the phrase appear nowhere.

## Results of the real-mail validation (2026-12-25)

Run by the project author in a kind cluster, with a dedicated mailbox and the timings above.
Results come from the pod events, or from the author's report for what was seen in the mailboxes.

| Check | Result |
|-------|--------|
| Configuring and arming in less than 15 minutes (SC-005) | Passed, duration estimated by the author |
| Spontaneous proof of life, and reply to an alert | Passed |
| Missing SECRET_1 | Passed: email rejected, deadline unchanged |
| Status request with SECRET_1 | Passed |
| Recipient rehearsal | Passed: the code matched |
| Alerts, then final email | Passed: sent 20 seconds after the deadline |
| Decryption on a computer and a phone | Passed, with Firefox on Android for the phone |
| Email moved to the junk folder | Passed once the folder was added to `folders`; the missing warning was fixed by T077 |
| Invalid change | Passed: the previous configuration was kept |
| New password refused | Passed: one login, one email. `status` showed an older error, fixed by T077 |
| Return to a valid configuration | Passed: armed again with a new countdown |
| Interruption | Passed: same deadline after the restart of the node |
| Upgrade to a new image | Passed: same deadline |
| Unreadable mailbox | Passed: no final email 75 minutes after the deadline. The waiting proof of life was accepted once access was restored |
| Disarm | Passed: nothing sent after the previous deadline |
| Leak check | Passed, for the logs of the last pod only: those of the earlier pods no longer existed |

**Not tried, or not recorded, with real emails**: `dry-run --send`, wrong title, status request
without SECRET_1 or after `disarm`, refused rehearsals (not confirmed, or in the pod), password
revoked while running, final email sent after an outage without proof of life, custom final title,
valid change of language, shorter duration, `passphrase` in `config.toml`, and deletion of old
Secrets.

## Before release

- A fluent speaker has reviewed the decryption instructions in each language (SC-007).
- Ten non-technical testers have tried to open a final message (SC-004).
- Configuring, testing and arming the switch took less than 15 minutes with an existing service
  account (SC-005).
