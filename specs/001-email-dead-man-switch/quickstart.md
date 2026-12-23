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
2. From the image, on your computer, run `simple-dms init`. Edit the configuration with your test
   addresses and these timings: `countdown = "30m"`, `alerts = ["20m", "10m"]`, `minimum_notice =
   "5m"`, `retry_interval = "1m"`, `mailbox_warning_interval = "10m"`. Keep the default 30-second
   check interval.
3. Still on your computer, run `simple-dms seal message.txt` with a short test message containing
   accents. **Expected**: `final.pdf` and `final.check` are created, and a message in Arabic is
   refused. With a value of SECRET_2 shorter than 16 characters, the command is refused.
4. Copy `deploy/overlays/example` to `deploy/overlays/test`, add `config.toml`, `final.pdf` and
   `final.check` to it, and set the namespace and image. Then deploy:

   ```bash
   kubectl apply -k deploy/overlays/test
   ```

   **Expected**: the pod runs, and its log reports a missing state until the switch is first armed.
5. Run these commands in the pod:

   ```bash
   kubectl exec -it deploy/simple-dms -- simple-dms rehearse --send
   kubectl exec -it deploy/simple-dms -- simple-dms arm
   kubectl exec -it deploy/simple-dms -- simple-dms status
   ```

   **Expected**: test emails reach only the monitored address, then the status is `armed` with a
   deadline in 30 minutes.

| Scenario | Action | Expected result |
|----------|--------|-----------------|
| Spontaneous proof of life | Before any alert, send a new email titled `simple-dms OK` with SECRET_1 | A confirmation arrives, and the deadline moves to 30 minutes after reception |
| Proof of life | After the first alert, reply with SECRET_1 | The deadline moves to 30 minutes after reception |
| Status request | Send an email titled `simple-dms status` with SECRET_1, then without it, then with it after `disarm` | The first reply shows the countdown and the deadline does not move, the second email gets no reply, and the third reply shows `disarmed` |
| Recipient rehearsal | Send an email with the subject `simple-dms rehearsal` and SECRET_1 | The recipient gets `test.pdf`, its code matches the report, and the deadline moves |
| Repeated recipient rehearsal | Wait for two more checks | No other test email is sent |
| Recipient rehearsal without SECRET_1 | Send the same subject without SECRET_1 | Nothing is sent to the recipient |
| Wrong title | Send SECRET_1 with the title `simple-dms`, then `OK` | The deadline does not move |
| Missing SECRET_1 | Reply without SECRET_1 | The deadline does not move |
| Unreadable mailbox | Block the pod's access to the IMAP server, for example with a NetworkPolicy, and wait past the deadline | One warning per 10 minutes, and no final email |
| Recovery | Restore access | The final email is sent once the notice period has passed |
| Final title | Set `final.subject` before the final email is sent | The recipient's email has exactly that title |
| Decryption | Open `message.pdf` on a computer and a phone | SECRET_2 reveals the exact message |
| Interruption | Arm again, then restart the cluster node | The state is kept and `last_check_at` advances again |
| Valid change | Change a recipient's language and apply the overlay | The pod restarts and a confirmation email arrives |
| Shorter duration | Reduce `countdown` so that the deadline has passed, then apply | A confirmation and a new alert arrive, and the final email waits for the full minimum notice |
| Invalid change | Change SECRET_2 without running `seal`, then apply | An error email arrives, and the previous configuration stays in use |
| Disarm | Run `simple-dms disarm` and wait past the deadline | No email is sent |

## Leak check

Search K8S_1, K8S_2, the persistent volume, the pod logs and the sent emails for SECRET_1, SECRET_2,
SECRET_3 and a distinctive phrase from the message. **Expected**: SECRET_1, SECRET_2 and SECRET_3
appear only in the `config.toml` of K8S_1 and K8S_2, and the phrase appears nowhere.

## Before release

- A fluent speaker has reviewed the decryption instructions in each language (SC-007).
- Ten non-technical testers have tried to open a final message (SC-004).
- Configuring, rehearsing and arming the switch took less than 15 minutes with an existing service
  account (SC-005).
