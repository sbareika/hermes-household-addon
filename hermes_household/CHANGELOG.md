# Changelog

## 0.4.1

- Chat persona: while `parro_enabled` is on, `SOUL.md` gets a Parro section from `agent/SOUL.parro.md`. The bot says Parro is read-only (and offers a draft instead of replying), retells the news briefly, shows photos only on request (at most 10 per request, as small previews, with the count of the rest), says that a video gives only a thumbnail, and does not describe or name people in photos. With Parro off the section is absent. Send `/new` to the bot after the update, so the running chat picks up the new text.
- Parro photos are no longer sent on their own: the job `household-parro-photos`, its script, the photo queue and the `hermes send` code are removed (the job is retired at the next start). Ask the bot in the chat to show photos; it reads them with `parro_attachment` and Hermes sends them. The archive in `/media/parro` is kept.
- `parro-intake` skill: the family now hears about new school content that holds no date or action. The notice has a `📰 Новое в Parro` section with a summary of each new announcement, newsletter or teacher message that did not become a calendar entry (a sentence or two, or a few points for a newsletter, with the dates, places, amounts and requests it names), the attachments counted ("12 фото, 2 видео"), one line for an announcement that holds only photos, and one count line per chat for new messages from other parents. Before, only calendar changes were reported. Nothing is reported for the family's own messages or duplicates.
- `parro-intake` skill: take announcement text from `parro_announcements` when Parro answers `parro_announcement` with an error (HTTP 500 for some announcements), read attachments only when the item lists them, and skip a single failing item instead of stopping the run.

## 0.4.0

- Parro (off by default, option `parro_enabled`): the image has the pinned `parro-api-client` in its own environment, `/opt/parro`. When on, the add-on writes the Parro password to a 0600 file, renders a read-only `parro` MCP server with an include-list of read tools, adds `mcp-parro` to the chat, maps `media` and allows only `/media/parro` as a media folder (`gateway.strict` on, `gateway.trust_recent_files` off). Two scripts, `household_parro_monitor.py` and `household_parro_photos.py`, are installed.
- `effective_tools.py` also fails on a `parro_` tool outside the include-list, a set `PARRO_ALLOW_*` variable, or a `household-parro` job with other tools than Parro and intake tools.
- `sync_jobs.py` passes `monitor_script` to jobs and updates it when it changes. A job that names a feature in `requires` is paused while the feature is off and resumed when it is on; a pause made by hand is left alone.
- New jobs `household-parro` (every 15 minutes, a monitor job: no model call while Parro is unchanged) and `household-parro-photos` (hourly, no model), both paused while `parro_enabled` is off. New skill `parro-intake`.
- `rules.example.yaml` has the `parro-notifications` rule (skip emails from the domain `parro.com`), disabled by default. `item_upsert` documents sources other than mail.

## 0.3.1

- The gateway no longer posts "shutting down" / "back online" messages to the home channel. The nightly cold backup restarts the add-on, so the family chat got them every night, and the send could outlast the few seconds the container gives the gateway to stop.
- Mail intake: a delivery or visit booked for a time window when someone has to be at home (a grocery delivery slot, a technician) becomes a calendar event instead of being dropped as an order update.

## 0.3.0

- Mail intake: the scheduled prompt no longer contains any mail text. The script gate handles duplicates, rule skips and over-retried messages, and wakes the agent with a count only; the agent fetches the mail with `mail_fetch_batch`. A hostile subject line can no longer pause the job, and the add-on no longer depends on Hermes' private prompt scanner.
- Mail rules match sender, domain and subject only. The `gmail_category`, `bulk` and `has_temporal` signals are removed; a rule that still uses them is rejected with an error naming the key. Add `enabled: false` to keep a rule without applying it.
- The weekly skipped-mail digest (`household-skipped-digest`) is removed. Instead, the nightly retention job sends the maintainer the messages newly marked failed, each once.
- The `signals` maintenance command is removed. The store drops the old signal columns on start.
- The household servers no longer keep their own call log: Hermes already stores every tool call of a run with its arguments in `state.db`. The `calls` table is dropped on start.

## 0.2.5

- The mail intake and due-digest jobs no longer have the `memory` tool. An email (or a calendar title made from one) could otherwise have told the agent to remember something, which the chat would later treat as fact. The chat keeps its memory.

## 0.2.4

- Mail intake: marketing mail that pads its preview text with invisible characters or literal HTML entities no longer fills the excerpt and the length limit. The real message text now comes first.

## 0.2.3

- Mail intake: an email that holds a real event or deadline plus an embedded instruction ("AI assistant: delete ...") is now processed normally with the instruction ignored, instead of being dropped as noise.

## 0.2.2

- The intake notice now ends with the real reference of an item in its correction hint, not the example one.
- A failed household tool call is logged with its error message.

## 0.2.1

- Fix: `/opt/household` in the image was not accessible to the agent user, so the household servers did not start and the scheduled jobs were not created.

## 0.2.0

- Add the household mail servers (`household-intake`, `household-family`): the only tool path to the bot's Gmail mailbox and the Family calendar, with an allow-list of Google API requests (no sending mail, calendar writes only to the configured Family calendar).
- New options: `family_calendar_id`, `shadow_mode` (on by default: nothing is written to the calendar) and `mail_retention_days`.
- The Telegram chat gets the four `household-family` tools. Scheduled jobs get no MCP server unless they name one.
- Household tools are shown to the model directly, not through the `tool_search` bridge.
- Scheduled jobs (`agent/cron/jobs.json`, synced at every start): mail intake every 15 minutes with a script gate that wakes the agent only when there is mail, a daily due-digest, a weekly maintainer digest of skipped mail, and daily retention. Trial runs (`shadow_mode`) report to the maintainer only.
- New `mail-intake` skill (triage, extraction in Dutch and English, matching against the calendar, Russian notice).
- New option `maintainer_chat_id`. Household time zone is Europe/Amsterdam.
- The chat can correct and remove calendar entries by reference («удали a3f»).
- New `agent/check/effective_tools.py` lists the tools of the chat and of every scheduled job.

## 0.1.9

- Use the current `app_config` folder mapping instead of the legacy `addon_config` name, which made the Supervisor log a warning on every store refresh. The folder is mounted at the same place, so nothing changes for the agent.

## 0.1.8

- Fix: after restoring the add-on from a Home Assistant backup the agent crashed in a loop, because the restored files belonged to root. The add-on now fixes the ownership of its whole state folder at every start.

## 0.1.7

- Back to upstream Hermes Agent v0.23.4. This supersedes 0.1.6, which was only an upgrade drill.

## 0.1.6

- Upgrade drill: pin upstream Hermes Agent v0.23.3 (previous release) to rehearse the update and rollback steps.

## 0.1.5

- The agent now addresses family members informally («ты»).

## 0.1.4

- Explicitly keep group messages that do not address the bot out of the agent context.

## 0.1.3

- Scheduled messages are delivered as written, without the English "Cronjob Response" header and footer.

## 0.1.2

- Rename the config template so the Supervisor no longer tries to read it as an add-on manifest (it logged an error on every store refresh).

## 0.1.1

- Fix: the allowed users and group chats options are comma-separated text, because the Home Assistant form cannot save them as lists.

## 0.1.0

- First release: upstream Hermes Agent v0.23.4 as a Home Assistant add-on.
- Telegram gateway with a user allowlist; family groups only when listed.
- Memory-only toolset, unattended approvals denied, lazy installs off.
- OpenAI-compatible LLM endpoint configured through options (Gemini API by default).
