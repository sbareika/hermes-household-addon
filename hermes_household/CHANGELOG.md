# Changelog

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
