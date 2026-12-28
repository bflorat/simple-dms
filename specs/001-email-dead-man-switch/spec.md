# Feature Specification: Email Dead Man's Switch

**Feature Branch**: `001-email-dead-man-switch`

**Created**: 2026-12-22

**Status**: Draft

**Input**: Summary of the user's request, updated 2026-12-23. The original description is in the
first version of this file (commit `48a67c8`).

simple-dms is a command-line dead man's switch. It sends a final encrypted email when the monitored
person has given no proof of life for a configurable time, after several alerts. It uses three kinds
of email address:

1. **Service account**: sends all emails and receives those of the monitored person.
2. **Monitored person**: receives alerts and warnings, and sends proofs of life and status
   requests.
3. **Recipients**: receive only the final email and recipient rehearsals. There can be any number of
   them, including none while the configuration is being prepared. At least one is required to arm
   the switch.

## Names of the Secrets

This table lists every secret. The labels below are used in the rest of this document and in all
other design documents.

| Label | What it is | Who knows it | Used for |
|-------|------------|--------------|----------|
| **SECRET_1** | Proof-of-life secret | Monitored person only | Proving they are alive, and requesting the status, by email |
| **SECRET_2** | PDF passphrase | Monitored person and recipients | Encrypting and opening the final and rehearsal PDFs. Kept by the user, for example in a password vault, and typed or pasted when a command on their computer asks for it. Never stored by the tool, sent to the cluster or sent by email |
| **SECRET_3** | Service account password | Monitored person only | Reading and sending email from the service account |
| **K8S_1** | Kubernetes Secret `simple-dms` | – | Holds the configuration supplied by the user: the settings, with SECRET_1 and SECRET_3, and the encrypted final message |
| **K8S_2** | Kubernetes Secret `simple-dms-active` | – | Holds the last valid copy of K8S_1, saved by the tool |

People who can read K8S_1 or K8S_2 in the cluster can also read SECRET_1 and SECRET_3, but not the
final message: they have only its encrypted form, and SECRET_2 is not there.

## States of the Switch

The **switch** is the dead man's switch itself: one installation of simple-dms. **Arming** it starts
the countdown to the final email. Until then, it sends no alert and no final email, so everything
can be prepared and tested safely. The switch is always in one of these states:

| State | Meaning | How it is reached |
|-------|---------|-------------------|
| **Disarmed** | No countdown is running. No alert or final email is sent | Initial state, even before anything is stored; when the user disarms the switch; or after a proof of life received during final delivery |
| **Armed** | The countdown is running. Alerts are sent as the deadline approaches, and each proof of life or valid configuration change restarts the countdown | When the user arms the switch |
| **Delivering** | The deadline has passed and the final email is being sent to each recipient | Automatically, once the deadline has passed and the required notice has been given |
| **Delivered** | The final email has been sent to every recipient and cannot be recalled | Automatically, after the last successful send |
| **Failed** | The configuration cannot be used. The tool does nothing more: no login, alert, reply or final email | Automatically, when no usable configuration is left, or when the mail server refuses the login of a new one (FR-061) |

From "disarmed" or "delivered", only arming the switch again starts a new countdown. The switch
leaves "failed" only when the user deploys other files that are valid, or arms it again.

A **check** is the work the tool repeats automatically, every 5 minutes by default: it reads new
emails, handles proofs of life and status requests, then sends any alert, warning or final email
that is due. "When a check runs" means the next time this happens.

The **stored state** is what the tool must remember between checks: whether the switch is armed,
the deadline, the last proof of life, the alerts already sent and the recipients already served.
The tool writes it itself, and uses it to resume where it was after a restart. It is separate from
the configuration, which the user writes, and contains no secret. If it is lost or damaged, nothing
is sent and the switch must be armed again.

Two functions test the switch without waiting for the deadline. Neither changes the countdown:

| Function | For whom | What it does |
|----------|----------|--------------|
| **Dry run** | The monitored person | Displays the emails that would be sent and can send them, marked as a test, to the monitored person only |
| **Recipient rehearsal** | The recipients | Sends them a test PDF, to check that they have SECRET_2 and can open the final message |

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Deliver the final message (Priority: P1)

The monitored person writes the settings and encrypts the final message with SECRET_2 (the PDF
passphrase) on their own computer. The command asks for SECRET_2 and does not store it. The
settings and the encrypted message together form the **configuration**, stored in K8S_1. They then
arm the switch. If they give no proof of life before the deadline, each recipient receives the
encrypted message with instructions for reading it.

**Why this priority**: This is the purpose of the product. Nothing else has value without it.

**Independent Test**: Arm a switch with test addresses, advance a controlled clock past the deadline
with no proof of life, then decrypt the received message using only the email's instructions and
SECRET_2.

**Acceptance Scenarios**:

1. **Given** a final message written by the user, **When** they encrypt it with SECRET_2 on their
   own computer, **Then** they obtain an encrypted message to add to the configuration, and neither
   the readable message nor SECRET_2 is ever sent to the cluster.
2. **Given** a valid configuration containing the settings and the encrypted final message, **When**
   the user arms the switch, **Then** the countdown starts.
3. **Given** an armed switch whose deadline has passed and whose required notice has been given,
   **When** a check reads the mailbox and finds no valid proof of life, **Then** every recipient
   receives the encrypted message and decryption instructions.
4. **Given** a final email that was accepted for one recipient but failed for another, **When** the
   retry interval has passed (or the longer wait of FR-059), **Then** only the failed recipient is
   retried.
5. **Given** a missing or invalid setting, **When** the user tries to arm the switch, **Then**
   arming is refused with an error naming the setting.
6. **Given** a final email already sent to all recipients, **When** further checks run, **Then** no
   more emails are sent, except replies to status requests and notices about configuration
   changes.
7. **Given** an armed switch whose final delivery has not started, even if its deadline has passed,
   **When** the user changes any setting, including durations, to another valid value, **Then** the
   change takes effect immediately, without arming again, and the countdown restarts from that
   moment: the new deadline is the time of the change plus the countdown duration, and checks,
   alerts and warnings follow the new values.
8. **Given** a configured title for the final email, **When** it is sent, **Then** every recipient
   sees exactly that title. **Given** none, **Then** each sees the default title in their language.
9. **Given** a configuration without recipients that is otherwise valid, **When** the user prepares
   the switch, **Then** the configuration is accepted, but arming is refused with an error saying
   that a recipient is needed.
10. **Given** a note configured for one recipient, **When** the final email or a recipient
    rehearsal is sent, **Then** only that recipient sees the note, exactly as written, after the
    decryption instructions.

---

### User Story 2 - Prove being alive by email (Priority: P1)

The monitored person sends an email containing SECRET_1 (their proof-of-life secret) to the service
account, from any device and at any time while the switch is armed. They do not need to wait for an
alert or reply to one. The countdown restarts.

**Why this priority**: Without a reliable way to reset the countdown, the switch would disclose the
message of a living person.

**Independent Test**: Place valid and invalid emails in a test mailbox, run a check for each, and
verify that only the valid ones move the deadline.

**Acceptance Scenarios**:

1. **Given** an armed switch, **When** a check finds an email from the monitored person whose body
   contains SECRET_1, **Then** the deadline is recalculated from the time the mailbox received it,
   and pending alerts are cancelled.
2. **Given** an email from the monitored person without SECRET_1, **When** a check runs, **Then**
   the deadline is unchanged and the rejection is logged without the email's content.
3. **Given** an email with SECRET_1 from another address, **When** a check runs, **Then** the
   deadline is unchanged.
4. **Given** a bounce or automatic reply, **When** a check runs, **Then** it is ignored, even if it
   contains SECRET_1.
5. **Given** a proof of life that has already been counted, **When** later checks see it again,
   **Then** it does not move the deadline.
6. **Given** a passed deadline and a valid proof of life in the mailbox, **When** the check runs
   before the final email is sent, **Then** the final email is not sent and the countdown restarts.
7. **Given** an armed switch and no alert sent yet in the current countdown, **When** the monitored
   person sends a new email with a title such as "simple-dms OK", in uppercase or lowercase, and
   SECRET_1, **Then** the full countdown restarts from its reception, exactly as for a reply to an
   alert.
8. **Given** a proof of life that has just been accepted, **When** the countdown restarts, **Then**
   the monitored person receives one confirmation email with the reception time, the new deadline
   and the date of the first alert, without SECRET_1.
9. **Given** a confirmation email that cannot be sent, **When** the check ends, **Then** the
   countdown has still restarted, and the confirmation is retried after the retry interval.

---

### User Story 3 - Be alerted before the deadline (Priority: P2)

The monitored person receives several alerts as the deadline approaches, so that forgetting to give
a proof of life does not trigger the final email.

**Why this priority**: Alerts prevent the most likely false trigger: a living person who forgot.

**Independent Test**: Advance a controlled clock through the alert schedule and verify that each
alert is sent once, to the monitored person only.

**Acceptance Scenarios**:

1. **Given** alerts configured daily over the last 5 days, **When** each time is reached without
   proof of life, **Then** one alert is sent stating the deadline, its time zone and how to give a
   proof of life, without revealing SECRET_1.
2. **Given** a first alert already sent, **When** a valid proof of life is received, **Then** the
   remaining alerts are cancelled and the schedule restarts from the new deadline.
3. **Given** downtime covering several alert times, **When** checks resume, **Then** a single alert
   is sent, not one for each missed time.
4. **Given** downtime that lasted beyond the deadline with no alert sent, **When** checks resume,
   **Then** an alert is sent first and the final email waits for the minimum notice period.

---

### User Story 4 - Handle an unreadable mailbox safely (Priority: P2)

If the service account mailbox cannot be read, the monitored person is warned and the final email is
held, because a proof of life may be waiting there.

**Why this priority**: It prevents an irreversible disclosure caused by a technical failure.

**Independent Test**: Make the test mailbox unreadable past the deadline, verify the warning and the
absence of a final email, then restore access and verify normal behavior.

**Acceptance Scenarios**:

1. **Given** an armed switch, **When** a check cannot read the mailbox, **Then** the error is
   logged, the monitored person is warned by email and reading is retried after the retry interval,
   or later if the login was refused (FR-059).
2. **Given** an outage that continues, **When** further checks fail, **Then** at most one warning is
   sent per configured warning interval.
3. **Given** a passed deadline and an unreadable mailbox, **When** checks run, **Then** the final
   email is not sent.
4. **Given** access is restored after the deadline, **When** a check finds no valid proof of life
   and the minimum notice has been given, **Then** the final email is sent.
5. **Given** the warning itself cannot be sent, **When** the user requests the status, **Then** both
   errors are shown.
6. **Given** a mail server that refuses the login, for example because the password has expired,
   **When** the refusals continue, **Then** the wait before each new attempt doubles, up to the
   configured maximum, so that the mail provider does not block the account.
7. **Given** repeated refusals, **When** the login works again, **Then** checks return to their
   normal rhythm without user action, and emails received in the meantime are read.

---

### User Story 5 - Verify and control the switch (Priority: P3)

The user checks the state of the switch, checks its emails with a dry run and disarms it when
needed.

**Why this priority**: It builds confidence in a tool that otherwise stays silent, but the switch
works without it.

**Independent Test**: Query, dry-run and disarm a test switch, and verify that no recipient is
contacted.

**Acceptance Scenarios**:

1. **Given** an armed switch, **When** the user runs the status command, **Then** they see the time
   remaining, the deadline, the last proof of life, the last successful mailbox reading, the next
   alert and any current error, and the countdown is unchanged.
2. **Given** a configured switch, **When** the user starts a dry run, **Then** every alert and each
   recipient's final email are displayed, or also sent only to the monitored person if requested,
   no recipient is contacted and the countdown is unchanged.
3. **Given** an armed switch, **When** the user disarms it, **Then** no alert or final email is sent
   until it is armed again.
4. **Given** an armed switch, **When** the user changes the configuration to another valid one,
   **Then** it is applied immediately and the monitored person receives a confirmation email that
   includes the new deadline.
5. **Given** an armed switch, **When** the new configuration is invalid, or its encrypted message is
   missing or damaged, **Then** the previous one stays in use, the error is logged and the monitored
   person is told by email.
6. **Given** a new configuration whose login the mail server refuses, **When** it is deployed,
   **Then** the user is warned and the switch becomes failed: no login, alert or final email, until
   they deploy other valid files or arm it again.
7. **Given** an armed switch, **When** neither the user's files nor the last valid copy can be used,
   **Then** the switch becomes failed, and the logs and the status command say so.

---

### User Story 6 - Use the tool in one's own language (Priority: P3)

The monitored person and each recipient read the tool's text in their configured language.

**Why this priority**: Recipients who cannot understand the instructions may not be able to read the
message, but the switch can first be delivered in English.

**Independent Test**: Generate every output and email in each supported language and check for
missing text.

**Acceptance Scenarios**:

1. **Given** a monitored person set to French and recipients set to German and Japanese, **When**
   emails are sent, **Then** each person receives the tool's text in their own language.
2. **Given** a text with no translation in the chosen language, **When** it is displayed or sent,
   **Then** the English version is used and the action still succeeds.
3. **Given** an unsupported language in the configuration, **When** the user arms the switch,
   **Then** arming is refused and the supported languages are listed.
4. **Given** a final message written in French and a German-speaking recipient, **When** they
   decrypt it, **Then** they read the original French text, unchanged.

---

### User Story 7 - Check that recipients can open the message (Priority: P2)

The user starts a recipient rehearsal from the command line, on their own computer, and enters
SECRET_2 when asked. Each recipient then receives a test email with a small encrypted PDF that
opens with SECRET_2, like the final message. It contains an explanation and a random 6-digit code,
the same for all recipients and also displayed to the user. Each recipient gives the code back to
the monitored person, which shows that they have SECRET_2 and can open the file.

**Why this priority**: If a recipient has lost SECRET_2, the final message is useless to them, and
nobody can fix it once the switch has triggered.

**Independent Test**: Start a recipient rehearsal from the command line with two test recipients,
open each PDF with SECRET_2 and check that both contain the code displayed.

**Acceptance Scenarios**:

1. **Given** a user's computer with the configuration, SECRET_2 entered when asked, and a switch
   that is armed or not, **When** the user starts a recipient rehearsal from the command line and
   confirms, **Then** each recipient receives a test PDF containing the same new code, and the
   command displays the code and the result for each recipient.
2. **Given** a user who starts a recipient rehearsal for one recipient, **When** they confirm,
   **Then** only that person is contacted. **Given** a user who does not confirm, **Then** nobody is
   contacted.
3. **Given** a value of SECRET_2 that does not match the final message, **When** the user starts a
   recipient rehearsal, **Then** recipients receive nothing and the command displays the reason.
4. **Given** a test email, **When** the recipient reads it, **Then** it clearly states that this is
   a test, that nothing has happened to the monitored person, and how to give the code back.
5. **Given** an armed switch, **When** a recipient rehearsal is run, **Then** the countdown and
   alerts are unchanged.

---

### User Story 8 - Ask for the status by email (Priority: P2)

The monitored person sends the service account an email with a special title and SECRET_1 in the
body, and receives a reply showing the countdown. This does not restart it, unless the deadline has
passed and the final email has not yet been sent to everyone.

**Why this priority**: It lets them check from any device that the switch works and how much time
remains, without access to the command line.

**Independent Test**: Send a status request to a test switch, compare the reply with the status
command, and verify that the deadline has not moved.

**Acceptance Scenarios**:

1. **Given** an armed switch, **When** a check finds an email from the monitored person with the
   status title, in uppercase or lowercase, and SECRET_1 in its body, **Then** they receive a reply
   with the state of the switch, the time remaining, the deadline, the last proof of life, the
   next alert, the last successful mailbox reading, any current error and whether the last
   configuration was rejected.
2. **Given** a valid status request before the deadline, **When** it is answered, **Then** the
   countdown and the alerts are unchanged.
3. **Given** a passed deadline and a final delivery that has not started, **When** a check finds a
   valid status request, **Then** it counts as a proof of life: the final email is not sent, the
   countdown restarts, and the reply says so.
4. **Given** a final delivery that has started but is not complete, even if no recipient has
   received the final email yet, **When** a check finds a valid status request, **Then** it counts
   as a proof of life: the remaining sends are cancelled, the switch is disarmed, and the reply
   says so.
5. **Given** a final email already sent to all recipients, **When** a check finds a valid status
   request, **Then** the reply says that the message has been delivered, and nothing else changes.
6. **Given** a status request without SECRET_1 or from another address, **When** a check runs,
   **Then** nobody receives a reply and the rejection is logged.
7. **Given** a disarmed switch, **When** a check finds a valid status request, **Then** the reply
   says that the switch is disarmed, and it stays disarmed.
8. **Given** several requests within the minimum reply interval, **When** checks run, **Then** a
   single reply is sent once the interval has passed.

### Edge Cases

- **Proof of life during partial delivery**: remaining sends are cancelled, the monitored person is
  told which recipients had already been contacted, and the switch is not automatically re-armed
  (FR-060).
- **Proof of life after complete delivery**: it is logged, and nothing can be recalled.
- **Status before the first arming**: the command says that no state is stored, either because the
  switch has never been armed or because its state was lost, and that arming creates it. It also
  shows whether the configuration is valid.
- **Mailbox unreadable for a very long time**: the final email stays on hold without a time limit,
  even if the password expired after the person's death. Sending without reading the mailbox could
  reveal the message of a living person.
- **Missing or corrupt state**: an error is reported and the final email is not sent.
- **System clock earlier than the last recorded check**: an error is reported and no alert or final
  email is sent until the clock is consistent. If the clock had jumped forward by mistake, arming
  the switch again ends the error at once, after showing both times and asking for confirmation.
  Meanwhile, no configuration change is applied, because its deadline would be wrong.
- **Two checks running at once**: only one acts, so no email is duplicated.
- **Interruption during a send**: if it is unknown whether a final email was accepted, it is sent
  again. A duplicate is preferable to a lost message.
- **SECRET_1 split or reformatted by the email client**: line wrapping and HTML formatting do not
  prevent recognition of SECRET_1.
- **No recipient configured**: the configuration is accepted before arming, so that it can be
  prepared in advance. Arming is refused.
- **All recipients removed while armed or during final delivery**: the change is rejected like an
  invalid configuration. The previous recipients stay in use, and the error email says so and
  explains that only disarming stops the final email.
- **Secret written by mistake in a text sent in clear**: the title of the final email, the notes to
  recipients and the monitored person's name are not encrypted. If one of them contains SECRET_1 or
  SECRET_3, arming is refused, and so is a configuration change. If one contains SECRET_2,
  encrypting the message and rehearsing are refused on the user's computer.
- **Malicious or malformed email**: an email whose title or body tries to inject commands, extra
  headers or false log lines has no effect other than being compared with the expected title and
  SECRET_1. An email that is too large, even from the monitored person, or that cannot be read, is
  rejected and logged, and never stops the checks or prevents other emails from being read.
- **Recipient rehearsal failing for one recipient**: the others are still sent, and the failure is
  reported. Nothing is retried automatically.
- **Encrypted message damaged in the cluster**: if no undamaged copy of the last valid
  configuration is left, the switch becomes failed (FR-061).
- **SECRET_2 changed without encrypting the message again**: the switch is not affected, and the
  message still opens with the previous value. A recipient rehearsal is refused.
- **Recipient rehearsal started in the cluster**: it is refused before asking for SECRET_2,
  which must never be entered there.
- **Temporary failure while validating a new configuration**: the last valid configuration stays in
  use and validation is retried; this is not reported as an invalid configuration.
- **New configuration refused at login**: the switch becomes failed, even if the refusal is
  temporary or the previous configuration still works (FR-061). If the previous password no longer
  works either, the warning cannot be emailed: it appears in the logs and the status command, and
  the pod is reported as not ready.
- **No valid configuration yet**: the error is logged and shown by the status command, but cannot be
  emailed.
- **Proof of life without `simple-dms` and `OK` in its title**: it is rejected and logged. The title
  of every alert contains both, so replying to an alert keeps them.
- **Emails received before arming**: they do not count as proof of life.

## Requirements *(mandatory)*

### Functional Requirements

**Setup and control**

- **FR-001**: Users MUST be able to configure the service account, one monitored person, any number
  of recipients, including none while preparing, their languages and optional notes, the display
  time zone, SECRET_1, the title of the final email, the proof-of-life and status titles, the
  minimum status reply interval, the maximum size of a received email, and every timing value:
  countdown duration, number and times of alerts, minimum notice period, check interval, retry
  interval, maximum retry interval, mailbox warning interval and mailbox search period.
- **FR-002**: The system MUST validate the whole configuration, including access to the service
  account for reading and sending, before arming.
- **FR-003**: Users MUST be able to arm and disarm the switch, start a dry run or a recipient
  rehearsal, and display its status, from the command line.
- **FR-058**: A dry run MUST display every scheduled alert and the final email of each recipient,
  with the dates of the current countdown, and, only if requested, send them to the monitored
  person, marked as a test. If no countdown is running, for example because the switch has never
  been armed, it MUST NOT invent dates: it MUST display an error message saying so, and show the
  emails with that message in place of the dates. It MUST NOT contact recipients or change the
  countdown.
- **FR-004**: The system MUST let the user encrypt the final message with SECRET_2 on their own
  computer, before it is added to the configuration, and MUST NOT store the plaintext message.
  Encrypting MUST be refused if SECRET_2 appears in the settings, including titles and notes, or if
  the settings conflict with it (FR-041).
- **FR-052**: Commands that need SECRET_2 MUST ask for it without displaying what is typed or
  pasted. They MUST run only on the user's computer, and MUST be refused in the cluster before
  asking for it. Encrypting MUST ask for it twice and refuse two different values. The tool MUST
  NOT accept it in any other way, and MUST NOT store or display it. The switch MUST work without
  it, and a configuration that contains it as a setting MUST be refused as invalid.
- **FR-056**: Encrypting MUST be refused if SECRET_2 is not complex enough. It MUST have 16 to 127
  characters, only unaccented letters, digits, spaces and common symbols (printable ASCII),
  including at least 8 different ones, and at least three of these four categories: lowercase
  letters, uppercase letters, digits, and other characters, including spaces. It MUST NOT contain
  the name or an email address given in the settings, ignoring case. The error MUST list the rules
  that are not met, without displaying SECRET_2. These rules do not apply to SECRET_1 or SECRET_3.
- **FR-037**: Encrypting MUST be refused, listing the characters concerned, if the final message
  contains any that recipients would not see correctly.
- **FR-050**: A configuration without recipients MUST be accepted while the switch is disarmed or
  delivered. Arming without a recipient MUST be refused. While the switch is armed or delivering, a
  change that removes all recipients MUST be rejected as an invalid change (FR-038, FR-039).
- **FR-005**: The system MUST NOT accept SECRET_1, SECRET_2 or SECRET_3 as command-line arguments.
- **FR-006**: SECRET_1, SECRET_3, the stored state and the encrypted message MUST be readable only
  by the tool and by the people who administer its environment.

**Proof of life**

- **FR-007**: The system MUST accept a proof of life only if its sender address is the monitored
  person's, its title is one of those in FR-048 (case-insensitive), its body contains SECRET_1, and
  the mailbox received it after arming.
- **FR-048**: The titles of received emails MUST be case-insensitive: `simple-dms OK`, `Simple-DMS
  ok` and `SIMPLE-DMS OK` are equivalent. The title MUST determine the purpose of the email: a
  proof of life if it contains every word of the configured proof-of-life title (`simple-dms` and
  `OK` by default), otherwise a status request if it contains every word of the configured status
  title (`simple-dms` and `status` by default), as whole words and in any order. Other text, such as
  "Re:" or "Fwd:", MUST be ignored. An email with any other title MUST be rejected and logged.
- **FR-041**: SECRET_1 MUST be different from SECRET_2. Encrypting and recipient rehearsals MUST be
  refused if they are the same or if one contains the other, ignoring case and spaces. SECRET_1 MAY
  be short and simple, but MUST contain letters, and MUST be recognized regardless of case.
- **FR-008**: The system MUST ignore bounces and automatic replies.
- **FR-053**: The system MUST treat everything in a received email as untrusted, including its
  title, sender, other headers and body. It MUST only compare this content with expected values. It
  MUST NOT execute or interpret it, follow its links, open its attachments, or copy it into an
  email, a log, a command or command output. An email that cannot be read MUST be rejected and
  logged, without affecting the other emails or the checks.
- **FR-055**: The system MUST check the size of each email before downloading any of it, and MUST
  reject and log an email larger than the configured maximum, 5 MiB by default, whoever sent it. It
  MUST process emails one at a time, so that neither a large email nor a large number of emails can
  exhaust its memory.
- **FR-054**: The system MUST refuse line breaks and control characters in every setting used in an
  email header, and MUST neutralize them in every external text that it logs or displays, such as
  mail server errors.
- **FR-042**: A proof of life MUST be accepted at any time while the switch is armed, whether or not
  an alert has been sent, and whether it is a new email or a reply. The only exception is a
  status request (FR-045).
- **FR-043**: Each accepted proof of life MUST be confirmed by email to the monitored person.
  Several found in the same check MUST receive a single confirmation. A failed confirmation MUST NOT
  affect the countdown.
- **FR-009**: A valid proof of life MUST set the deadline to its mailbox reception time plus the
  countdown duration, and MUST be counted only once. It MUST NOT move the deadline earlier. During
  final delivery, FR-060 applies instead.
- **FR-060**: A valid proof of life received once final delivery has started, but before the final
  email has been sent to every recipient, MUST cancel the remaining sends and disarm the switch.
  The monitored person MUST be told by email which recipients, if any, had already been contacted.
  If this email fails, it MUST be retried until it is sent or the switch is armed again.
- **FR-010**: The system MUST read the mailbox successfully in the same check before sending the
  final email.
- **FR-062**: Arming and the status command MUST warn the user if only the inbox is read because the
  mail server does not identify its junk folder. Arming MUST also list the other folders of the
  mailbox. The warning MUST NOT prevent arming, and MUST end once another folder is read.

**Alerts and warnings**

- **FR-011**: The system MUST send each scheduled alert at most once per countdown, combining alerts
  missed during downtime into one.
- **FR-012**: The system MUST NOT send the final email until at least one alert of the current
  countdown was accepted for delivery and the minimum notice period has elapsed since then.
- **FR-013**: When the mailbox cannot be read, whatever the state of the switch, the system MUST
  log the error and retry after the configured retry interval, or later if the login was refused
  (FR-059). While the switch is armed or delivering, it MUST also warn the monitored person at most
  once per configured warning interval.
- **FR-059**: When the mail server refuses the login, for reading or sending, the system MUST wait
  before logging in again for either. The wait MUST start at the retry interval and double after
  each consecutive refusal, up to the configured maximum retry interval. Attempts MUST never stop
  completely, except in the case of FR-061. A successful login of the kind that was refused,
  arming, or a new valid configuration MUST end the wait. The status command MUST show the number
  of refusals and the time of the next attempt.
- **FR-014**: Alerts, warnings, proof-of-life confirmations, status replies, delivery interruption
  notices, configuration notices and dry-run emails MUST be sent only to the monitored person.

**Final email**

- **FR-015**: The system MUST send the final email to every recipient once the deadline has passed
  and FR-010 and FR-012 are met.
- **FR-016**: The final email MUST contain the encrypted message and decryption instructions that
  use free tools available on common desktop systems. It MUST state that SECRET_2 was shared in
  advance, without including it.
- **FR-049**: The title of the final email MUST be configurable. It MUST be sent exactly as
  written, including uppercase and lowercase letters, in every recipient's email, without
  translation. If it is not set, a default title in each recipient's language MUST be used. A title
  that contains SECRET_1, SECRET_2 or SECRET_3 MUST be refused, because titles are not encrypted.
- **FR-051**: Users MUST be able to add an optional note for each recipient. It MUST appear only in
  that recipient's final and rehearsal emails, after the decryption instructions and without
  replacing them, exactly as written and without translation. A note that contains SECRET_1,
  SECRET_2 or SECRET_3 MUST be refused, because the text of an email is not encrypted. Notes MUST
  NOT appear in logs.
- **FR-017**: The system MUST track delivery separately for each recipient, retry failures after
  the configured retry interval or later if the login was refused (FR-059), and never record a
  failed send as successful.
- **FR-018**: Recipients MUST NOT see each other's addresses.
- **FR-019**: Once the final email has been sent to all recipients, the system MUST send nothing
  more automatically until the user explicitly arms it again, except replies to status requests and
  notices about configuration changes (FR-039).

**Operation**

- **FR-020**: Checks MUST run automatically at the configured interval, and resume after a restart
  or downtime without user action, except when the switch is failed (FR-061).
- **FR-021**: All emails MUST be sent from the service account.
- **FR-022**: SECRET_1, SECRET_2 and SECRET_3 MUST NOT appear in any email sent by the tool, log or
  command output.
- **FR-023**: The system MUST log every proof of life, rejected email, check, alert, warning, final
  send and failure, and the result of every other email it tries to send, with a timestamp, and
  without secrets or message content.

**Languages**

- **FR-024**: All command output and email text MUST be available in English, French, Spanish,
  German, Italian, Portuguese, Dutch, Polish, Czech, Romanian, Swedish, Danish, Greek, Ukrainian,
  Turkish, Simplified Chinese, Japanese and Korean.
- **FR-025**: Language MUST be configurable for the monitored person and for each recipient. The
  monitored person's language also applies to command output.
- **FR-026**: Missing translations MUST fall back to English, and the user's final message MUST NOT
  be translated or altered.

**Recipient rehearsal**

- **FR-031**: Users MUST be able to start a recipient rehearsal for all recipients or one, after
  confirmation. It MUST start only from the command line, never from an email or a schedule.
- **FR-032**: The test PDF MUST use SECRET_2 and the same encryption settings as the final message.
  The system MUST first verify that SECRET_2 is the one used for the final message, and otherwise
  send nothing to recipients and report the error.
- **FR-033**: Each test PDF MUST contain an explanation and a random 6-digit code. The code MUST be
  new for each recipient rehearsal and the same for all its recipients. It MUST NOT appear in the
  email's text or in logs.
- **FR-034**: The rehearsal email MUST be in the recipient's language, state clearly that it is a
  test, include the same decryption instructions as the final email, and direct replies to the
  monitored person. It MUST NOT contain the final message.
- **FR-035**: After a recipient rehearsal, the command MUST display the code and, for each
  recipient, whether the email was sent. The code MUST NOT be stored or emailed outside the
  encrypted test PDF.
- **FR-036**: A recipient rehearsal MUST NOT change the countdown, alerts or final delivery.

**Status**

- **FR-057**: The status MUST be available both from the command line and by email. The command
  MUST show at least everything the email reply contains, in every state, and MUST NOT change the
  countdown or need SECRET_1. It MUST also show the timing values in effect and the delivery status
  of each recipient. If no configuration can be read, it MUST show the settings as unavailable, in
  the system language if supported, or in English.
- **FR-044**: An email that meets the proof-of-life conditions, including SECRET_1, and whose title
  makes it a status request (FR-048) MUST receive a reply with the content
  listed in User Story 8. Without SECRET_1, it MUST be rejected and logged, without a reply.
- **FR-045**: A status request MUST NOT change the countdown or alerts, except when the deadline
  has passed and the final email has not yet been sent to all recipients. It MUST then count as a
  proof of life.
- **FR-046**: The reply MUST be sent only to the monitored person's configured address, whatever
  reply address the request contains, and MUST NOT name the recipients.
- **FR-047**: Status requests MUST be answered in every state except failed, once the switch has
  been armed for the first time, and at most once per configured minimum reply interval.

**Timing settings**

- **FR-027**: Every timing value MUST have a documented default that the user can override without
  modifying the tool. The status command MUST show the values in effect.
- **FR-028**: Arming MUST be refused, with an error naming the setting, if a duration is not
  positive, no alert is configured, an alert falls outside the countdown, or the minimum notice,
  check interval, retry interval or maximum retry interval is not shorter than the countdown, or
  the maximum retry interval is shorter than the retry interval.
- **FR-029**: Every valid configuration change, including durations, MUST take effect immediately,
  without arming again, or as soon as the clock is right if it is behind the last check. If the
  switch is armed, any such change, whatever the setting, MUST restart the countdown: the deadline
  becomes the time the change takes effect plus the countdown duration, and the alerts start again.
  The final email therefore always follows a new alert and the full minimum notice. An invalid
  change, or applying an identical configuration again, MUST NOT restart it. A change made during
  final delivery MUST NOT stop the delivery.

**Configuration changes**

- **FR-038**: When any part of the configuration changes, whether the settings or the encrypted
  final message, the system MUST validate the whole of it, including that the encrypted message is
  undamaged, before using it. Until then, and if it is invalid, the last valid configuration MUST
  stay in use, even after a restart. The only exception is FR-061.
- **FR-061**: The switch MUST become failed if neither the user's files nor the last valid copy can
  be used, or if the mail server refuses the login of a new configuration, for reading or sending.
  This state MUST be stored, so that it survives a restart, and nothing more MUST be done: no
  login, alert, reply or final email. The error MUST be logged and shown by the status command.
  After a refused login, the system MUST first try once to warn the monitored person by email,
  using the previous configuration. If the switch is already failed, another refusal MUST NOT send
  a new warning. Only deploying other files that are valid and whose login is accepted, or arming
  the switch, MUST end this state. If the switch was armed, the countdown MUST then restart in
  full. A mail server that cannot be reached is not a refusal, and an invalid change does not make
  the switch failed while the last valid copy can be used. Before the first arming, there is no
  stored state: the refusal is logged, the warning is attempted once and nothing more is done until
  one of the same user actions.
- **FR-039**: After a valid change, the monitored person MUST receive a confirmation email. After
  an invalid one, they MUST receive an error email and the error MUST be logged. FR-061 defines the
  cases where this email is attempted only once or cannot be sent. Each change MUST be notified
  once, without revealing any secret.

**Mailbox reading**

- **FR-040**: The system MUST examine only new emails from the configured search period, and MUST
  download an email's body only if its sender and title match. After an interruption longer than
  that period, the search MUST go back to the last successful reading.

### Key Entities

- **Switch**: the countdown and its state (see [States of the Switch](#states-of-the-switch)),
  deadline, last proof of life, last successful mailbox reading and last error.
- **Service account**: the mailbox that sends all emails and receives proofs of life.
- **Monitored person**: the person whose proof of life is expected; has one address and a language.
- **Recipient**: a person who receives the final email; has an address, a language, an optional
  note and a delivery status.
- **Proof of life**: a valid email from the monitored person, with its mailbox reception time.
- **Alert**: a scheduled reminder, relative to the deadline, with its sending status.
- **Configuration**: the settings, including SECRET_1 and SECRET_3, and the encrypted final message,
  but not SECRET_2. The user supplies them together in K8S_1.
- **Final message**: the text for the recipients, encrypted by the user before it is added to the
  configuration, and its creation date.
- **Recipient rehearsal**: a one-time test for one or all recipients, with one random code. It is
  not kept.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In simulations covering at least one year of operation, the final email is never sent
  before the deadline or when a valid proof of life is available.
- **SC-002**: With working email services and notice already given, all recipients are sent the
  final email within two check intervals after the deadline.
- **SC-003**: 100% of simulated outages and restarts resume without user action, except when the
  switch is failed (FR-061), and without repeating an alert or a confirmed final send.
- **SC-004**: At least 9 out of 10 non-technical testers with SECRET_2 can read the final message
  within 15 minutes, using only the email's instructions.
- **SC-005**: A user with an existing service account can configure, dry-run and arm the switch in
  under 15 minutes.
- **SC-006**: A search of all stored files, logs, outputs and sent emails finds no plaintext
  message; SECRET_1 and SECRET_3 are found only in the protected configuration, and SECRET_2
  nowhere.
- **SC-007**: All 18 languages cover 100% of the tool's text at release, and the decryption
  instructions in each have been reviewed by a fluent speaker.

## Assumptions

- **Timing defaults**: the countdown lasts 14 days, alerts are sent 5, 4, 3, 2 and 1 days before
  the deadline, the minimum notice is 24 hours, checks run every 5 minutes, failed operations are
  retried after 5 minutes, refused logins after at most 6 hours, mailbox warnings are at least 24
  hours apart and mailbox searches cover 2 days. These are only defaults; each one is a setting
  (FR-001, FR-027).
- **User-imposed constraints**: the product is a command-line tool that runs in a Kubernetes pod.
  This replaces the systemd timer of the original description (changed on 2026-12-22). The pod runs
  permanently, and the default check interval went from 30 seconds to 5 minutes to limit logins to
  the mail provider (both changed on 2026-12-23).
- **Host**: the user has access to a cluster with persistent storage and outgoing access to the mail
  servers. If the cluster or its storage is permanently lost, nothing is sent.
- **Storage of SECRET_2**: the user decided on 2026-12-23 to keep SECRET_2 in their own password
  vault and out of the tool and the cluster. Reading the cluster's Secrets or backups is therefore
  not enough to read the final message, unless SECRET_2 can be guessed. If the user loses it,
  recipients can still open the current message, but a new one needs a new SECRET_2.
- **Checks on SECRET_2**: the cluster cannot detect that a title or note contains SECRET_2. This is
  checked on the user's computer when encrypting, so the message must be encrypted again after
  changing a title or note.
- **Service account**: it is dedicated to simple-dms and supports standard mailbox reading and
  sending. Each installation manages one switch.
- **Shared failure**: warnings use the same service account, so they may also fail when the account
  is unavailable. The error then appears only in logs and status. The user should choose a password
  that does not expire, because the final email cannot be sent without it.
- **Sharing of SECRET_2**: the same value is shared by all recipients. Giving it to them is the
  user's responsibility.
- **Contact with recipients**: they receive only the final email and the recipient rehearsals
  started by the user. The recipient rehearsal was added on 2026-12-23 and extends the original
  description.
- **Rehearsal code**: each recipient gives it to the monitored person, who compares it. The tool
  does not process the answer. Because the code is shared, a recipient could get it from another
  one instead of opening the PDF. The user asked for a single code on 2026-12-23.
- **Supported scripts**: Arabic and Hindi were removed from the original list of 20 languages on
  2026-12-23, to keep dependencies to a minimum. The final message cannot use scripts that need
  complex or right-to-left layout.
- **Final message**: it is text only; attachments are out of scope for this version.
- **Confirmation**: the absence of a confirmation email is the sign that a proof of life was not
  accepted. Rejected emails receive no answer, so that a stranger learns nothing from the tool.
- **Strength of SECRET_1**: it travels by email and protects against accidental or forged resets,
  not against someone who can read the monitored person's or service account's mailbox.
