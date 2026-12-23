# Quickstart: Validating the Feature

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
```

Expected: all tests pass without contacting an external service. They include a simulated year, an
interruption at every state write, and every text in all 18 languages.

## Real-mail validation

Use only your own addresses.

1. Build the image and make it available to the cluster.
2. From the image, on your computer, run `simple-dms init`. Edit the configuration with your test
   addresses and these timings: `countdown = "30m"`, `alerts = ["20m", "10m"]`,
   `minimum_notice = "5m"`, `retry_interval = "1m"`, `mailbox_warning_interval = "10m"`. Keep the
   default 30-second check interval.
3. Still on your computer, run `simple-dms seal message.txt` with a short test message containing
   accents. **Expected**: `final.pdf` and `final.check` are created, and a message in Arabic
   is refused. With a passphrase shorter than 16 characters, the
   command is refused.
4. Copy `deploy/overlays/example` to `deploy/overlays/test`, add `config.toml`, `final.pdf` and
   `final.check` to it,
   and set the namespace and image. Then deploy:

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
| Proof of life | After the first alert, reply with the secret | The deadline moves to 30 minutes after reception |
| Dry run | Send an email with the subject `simple-dms dry run` and the secret | The recipient gets `test.pdf`, its code matches the report, and the deadline moves |
| Repeated dry run | Wait for two more checks | No other test email is sent |
| Dry run without secret | Send the same subject without the secret | Nothing is sent to the recipient |
| Wrong secret | Reply without the secret | The deadline does not move |
| Unreadable mailbox | Set a wrong `imap_host` in the overlay, apply it and wait past the deadline | One warning per 10 minutes, and no final email |
| Recovery | Restore `imap_host` and apply again | The final email is sent once the notice period has passed |
| Decryption | Open `message.pdf` on a computer and a phone | The passphrase reveals the exact message |
| Interruption | Arm again, then restart the cluster node | The state is kept and `last_check_at` advances again |
| Disarm | Run `simple-dms disarm` and wait past the deadline | No email is sent |

## Leak check

Search the Secret, the persistent volume, the pod logs and the sent emails for the passphrase, the
secret and a distinctive phrase from the message. **Expected**: the passphrase and secret appear only
in `config.toml`, and the phrase appears nowhere.

## Before release

- A fluent speaker has reviewed the decryption instructions in each language (SC-007).
- Ten non-technical testers have tried to open a final message (SC-004).
