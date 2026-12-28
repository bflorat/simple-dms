# Contract: Emails

> **SECRET_1**: proof-of-life secret. **SECRET_2**: PDF passphrase. **SECRET_3**: service account
> password. **K8S_1**: Kubernetes Secret supplied by the user. **K8S_2**: last valid copy of K8S_1,
> saved by the tool. Details in [spec.md](../spec.md#names-of-the-secrets).

Every email is sent from the service account as plain UTF-8 text, with a unique `Message-ID` and
`Auto-Submitted: auto-generated`. Each email has exactly one addressee.

| Email | Sent to | Language | Must contain |
|-------|---------|----------|--------------|
| Alert | Monitored person | Theirs | Deadline with UTC offset, remaining time, and how to reply with SECRET_1 |
| Proof-of-life confirmation | Monitored person | Theirs | That the proof of life was accepted, its reception time, the new deadline and the date of the first alert, and what to do if they did not send it (change SECRET_1) |
| Status reply | Monitored person | Theirs | State of the switch, time remaining, deadline, last proof of life, next alert, last successful mailbox reading, current errors, and whether the last configuration was rejected. If the request counted as a proof of life: that the countdown has restarted, or that the remaining sends were cancelled and the switch is disarmed. Never names recipients |
| Mailbox warning | Monitored person | Theirs | Time of the failure, a redacted error, that the final email is on hold and, if the login was refused, that the password must be checked and when the next attempt will be made |
| Delivery interrupted | Monitored person | Theirs | Which recipients had already been contacted, or may have been if a send was interrupted, and that the switch is now disarmed |
| Recipient rehearsal | Each selected recipient | Theirs | That this is a test and the monitored person is fine, decryption instructions, the recipient's note if any, how to give the code back, and the encrypted test PDF |
| Configuration applied | Monitored person | Theirs | Names of the changed settings without their values, the switch's status, the timing values and deadline now in effect, that the countdown has restarted if the switch is armed, and a notice if no recipient is configured |
| Configuration error | Monitored person | Theirs | Names of the settings in error, and that the previous configuration stays in use. If all recipients were removed: that the previous ones will still receive the final email unless the switch is disarmed. If the login was refused: instead, that the switch has failed and does nothing more, that the final email will not be sent, and how to restart |
| Final | Each recipient | Theirs | Who the message is from, decryption instructions, the recipient's note if any, and the encrypted PDF |

## Rules

- No email contains SECRET_1, SECRET_2 or SECRET_3. This is checked on the complete text just before
  sending; a match blocks the send and records an error. The pod does not know SECRET_2, so for
  SECRET_2 this check runs only on the user's computer.
- Nothing from a received email is copied into a sent one, not even in replies and confirmations.
- The title of the final email is `final.subject`, sent exactly as written, or a translated default.
  Every other title contains `simple-dms`. Only alert titles also contain every word of
  `proof_of_life.subject`, in all languages, for example "[simple-dms] OK? 3 days left", so that a
  reply is a proof of life.
- The alert asks the person to reply, or to send an email with that title, containing SECRET_1. It
  does not quote SECRET_1.
- The final email says that the passphrase (SECRET_2) was shared in advance by the monitored person.
  It does not claim that the person has died, only that they have not responded.
- The final email names no other recipient.
- The final attachment is named `message.pdf` and the rehearsal attachment `test.pdf`, both with
  type `application/pdf`.
- The rehearsal email has the translated `[TEST]` marker and a `Reply-To` set to the monitored
  person. To the recipient, the code appears only inside the PDF.
- Test emails sent by `dry-run --send` have a translated `[TEST]` marker in the subject and first
  line.

## Decryption instructions

Text for recipients uses the word "passphrase", never the label SECRET_2.

1. Save the attachment on a computer or phone.
2. Open it with a web browser or any PDF reader.
3. Enter the passphrase exactly as it was given, including capital letters and spaces.
4. If it does not open, try another free PDF reader.

These instructions are built in and translated. If the recipient has a `note`, it follows them
under a translated heading such as "Note from Alex", exactly as written. It never replaces them and
is never shown to another recipient.

## Proof of life

Sent by the monitored person to the service account, at any time while the switch is armed:

- **From**: the monitored person's address
- **Subject**: contains every word of `proof_of_life.subject`, `simple-dms` and `OK` by default, as
  whole words, in any order. Case-insensitive. Examples: "simple-dms OK", "SIMPLE-DMS ok", "Re:
  [simple-dms] OK? 3 days left"
- **Body**: contains SECRET_1

## Status request

Sent by the monitored person to the service account:

- **From**: the monitored person's address
- **Subject**: contains every word of `status_request.subject`, `simple-dms` and `status` by
  default, as whole words, in any order. Case-insensitive. Examples: "simple-dms status", "Fwd:
  Simple-dms status". A title that also contains every word of `proof_of_life.subject` is a proof of
  life
- **Body**: contains SECRET_1

It is answered at the next check, in every state except `failed`, after the first arming. It does
not restart the countdown, unless the deadline has passed and the final email has not yet been sent
to everyone. Automatic emails are ignored.

## Size limit

Any received email larger than `mailbox.max_email_size` (5 MiB by default) is ignored and logged,
even if it is a valid proof of life. The missing confirmation shows that it was not accepted. The
limit includes attachments, so send proofs of life without photos or files.
