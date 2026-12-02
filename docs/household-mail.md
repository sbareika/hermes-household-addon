# Household mail: operation

Day-to-day operation of the mail intake once the [Google setup](google-setup.md) is done. The jobs and
the tool boundaries are described in the add-on [README](../hermes_household/README.md#household-mail).

## Trial run (shadow mode)

The add-on option `shadow_mode` is `true` by default. In shadow mode mail is processed as usual, but
nothing is written to the Family calendar: notices are marked as a trial and go to `maintainer_chat_id`
only. Turn the option off and restart the add-on to write entries and send notices to
`telegram_home_channel`.

## Rules

`household/rules.yaml` in the add-on config folder holds the rules (format:
[rules.example.yaml](../hermes_household/agent/mcp/household/rules.example.yaml)). Rules match on the
sender, the domain and the subject. They are checked in order on every run, so an edit applies from the
next run without a restart.

- `action: skip` for senders that are never relevant. The message is labelled and never reaches the model.
- `action: process` for trusted senders (school, club). The model skips triage and reads the content.
- `enabled: false` keeps a rule in the file without applying it.

## Parro notification emails

Parro emails (domain `parro.com`) only say that something new is waiting in the app. They are
classified as a pointer and produce a "check Parro" notice, until the add-on reads Parro itself (option
`parro_enabled`, see the [README](../hermes_household/README.md#parro)). When that works, turn on the rule
`parro-notifications` in `household/rules.yaml` (it is in the
[example](../hermes_household/agent/mcp/household/rules.example.yaml) with `enabled: false`):

```yaml
  - id: parro-notifications
    action: skip
    domain: parro.com
```

- The emails are then skipped by rule, no notice is sent, and the new content reaches the family from the
  `household-parro` job within 15 minutes (photos within the hour).
- While Parro cannot be read, the family gets nothing from Parro, because these emails are skipped. The
  maintainer gets a failure alert, at most one per 6 hours.
- **Remove or disable the rule again when `parro_enabled` is turned off.** Otherwise nobody hears about new
  Parro content. The next Parro email then produces a pointer notice again.

## What happens to a message

Each message in the bot mailbox gets the Gmail label `household/processed` and a label with its outcome
(`household/outcome/<outcome>`), so you can look up what the agent decided in Gmail. A message that is
not completed after 3 runs is labelled `household/failed`. The nightly retention job sends the
maintainer the newly failed messages (sender, subject, reason), each once. Look at them in the bot
mailbox and forward them to yourself if something needs attention.

To correct a calendar entry, reply to the notice in Telegram ("remove it", "it starts at 19:30"). An
entry removed this way is not recreated by later mail about the same thing.

## Pause and rollback

- **Pause the intake:** in the container, `hermes cron pause household-mail-intake` as the `hermes`
  user (see [Tool boundaries](../hermes_household/README.md#tool-boundaries) for opening a shell).
  `hermes cron resume household-mail-intake` resumes it. A restart of the add-on keeps a paused job paused.
- **Stop calendar writes but keep the notices:** turn `shadow_mode` back on.
- **Turn the mail off completely:** follow [Undo](google-setup.md#undo). Entries already in the Family
  calendar stay until you delete them or the calendar.
- **Bad release:** see [Update and rollback](../hermes_household/README.md#update-and-rollback).
