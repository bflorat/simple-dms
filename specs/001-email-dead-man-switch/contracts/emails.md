# Contract: Emails

Every email is sent from the service account as plain UTF-8 text, with a unique `Message-ID` and
`Auto-Submitted: auto-generated`. Each email has exactly one addressee.

| Email | Sent to | Language | Must contain |
|-------|---------|----------|--------------|
| Alert | Monitored person | Theirs | Deadline with UTC offset, remaining time, and how to reply with the secret |
| Mailbox warning | Monitored person | Theirs | Time of the failure, a redacted error, and that the final email is on hold |
| Delivery interrupted | Monitored person | Theirs | Which recipients had already been contacted, and that the switch is now disarmed |
| Dry run | Each selected recipient | Theirs | That this is a test and the monitored person is fine, decryption instructions, how to give the code back, and the encrypted test PDF |
| Message error | Monitored person | Theirs | That the final message does not match the passphrase and must be sealed again. Sent at most once per mailbox warning interval |
| Dry-run report | Monitored person | Theirs | Each recipient's code and any failure, or why the dry run was refused |
| Final | Each recipient | Theirs | Who the message is from, decryption instructions, and the encrypted PDF |

## Rules

- No email contains the secret, passphrase or credentials. This is checked on the complete text just
  before sending; a match blocks the send and records an error.
- The alert asks the person to send their secret but does not quote it.
- The final email says that the passphrase was shared in advance by the monitored person. It does
  not claim that the person has died, only that they have not responded.
- The final email names no other recipient.
- The final attachment is named `message.pdf` and the dry-run attachment `test.pdf`, both with type
  `application/pdf`.
- The dry-run email has the translated `[TEST]` marker and a `Reply-To` set to the monitored person.
  To
  the recipient, the code appears only inside the PDF.
- Test emails sent by `rehearse --send` have a translated `[TEST]` marker in the subject and first
  line.

## Decryption instructions

1. Save the attachment on a computer or phone.
2. Open it with a web browser or any PDF reader.
3. Enter the passphrase exactly as it was given, including capital letters and spaces.
4. If it does not open, try another free PDF reader.

## Dry-run request

Sent by the monitored person to the service account:

- **From**: the monitored person's address
- **Subject**: exactly `dry_run.subject`, ignoring case and surrounding spaces
- **Body**: contains the proof-of-life secret. The PDF passphrase must not be sent.

It is handled at the next check while the switch is armed, contacts all recipients, and also counts
as a proof of life.
