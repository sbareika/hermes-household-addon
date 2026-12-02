# Hermes Household Agent

A thin Home Assistant add-on that runs the upstream [Hermes Agent](https://github.com/NousResearch/hermes-agent) as a locked-down family assistant over Telegram. Nothing from upstream is forked: the `Dockerfile` starts from a pinned upstream image and only adds a start script and generic agent configuration.

- The agent only connects outward (Telegram long polling and the LLM endpoint). The add-on publishes no ports and has no Home Assistant or Supervisor API access.
- The agent has memory tools and a few household tools only. See [Tool boundaries](#tool-boundaries).
- This repository is public. It holds no household data: secrets and personal settings live in the add-on options.

## Install

1. In Home Assistant, open the app store (**Settings > Apps**, called **Add-ons** in older versions), then the menu (top right) > **Repositories**, and add `https://github.com/sbareika/hermes-household-addon`.
2. Open **Hermes Household Agent** and click **Install**. The first install builds the image on the server and takes a few minutes.
3. Fill in the **Configuration** tab (see [Options](#options)), then **Start**.
4. On the **Info** tab, turn **Watchdog** on and leave **Auto update** off (see [Crash recovery](#crash-recovery) and [Update](#update-and-rollback)).

## Options

| Option | Description |
| --- | --- |
| `telegram_bot_token` | Bot token from BotFather. Secret. |
| `telegram_allowed_users` | Comma-separated numeric Telegram user IDs of the family members, for example `111,222`. Required. Everyone else is ignored. |
| `telegram_group_chats` | Comma-separated chat IDs of family groups (group IDs are negative) where the bot may answer (mentions and replies only). Empty means every group is ignored. |
| `telegram_home_channel` | Chat ID where the family receives notices from scheduled jobs. Default: the maintainer. |
| `llm_base_url` | OpenAI-compatible endpoint. Default: the Gemini API. |
| `llm_api_key` | API key for that endpoint. Secret. |
| `llm_model` | Model name, for example `gemini-flash-latest` or an Azure OpenAI deployment name. |
| `family_calendar_id` | ID of the Family Google calendar the mail intake writes to (calendar settings > Integrate calendar). Only needed for [household mail](#household-mail). |
| `maintainer_chat_id` | Telegram chat ID that receives trial-run notices, the list of mail that could not be processed and job failure alerts. Default: the first allowed user. |
| `shadow_mode` | `true` (default): mail is processed and reported, but nothing is written to the calendar. Turn it off to write entries. |
| `mail_retention_days` | Days before processed mail in the bot mailbox is moved to the bin (default 60). |
| `parro_enabled` | `false` (default). Turn on to read the family's Parro parent account, read-only. See [Parro](#parro). |
| `parro_username` | Parro parent account login. Required when `parro_enabled` is on. |
| `parro_password` | Parro parent account password. Secret. Required when `parro_enabled` is on. |

To switch to the Azure OpenAI fallback, change `llm_base_url`, `llm_api_key` and `llm_model` and restart.

The add-on refuses to start until the token, the key, the endpoint, the model and at least one allowed user are set, and says which one is missing in the log.

Larger personal files (for example sender rule lists in later changes) go in the add-on's config folder, `/addon_configs/<slug>/`, which you can edit with the File editor or Samba. Hermes keeps its state in the `hermes` subfolder there, and Home Assistant backups include it.

## How it works

No file other than the add-on manifest may be named `config.*`: the Supervisor reads every such file in the repository as an add-on manifest.

- `run.sh` renders `agent/hermes.template.yaml` and the options into `/config/hermes` (`HERMES_HOME`), copies `agent/SOUL.md`, and hands over to the upstream entrypoint, which runs the gateway in the foreground.
- Managed files (`config.yaml`, `SOUL.md` and the managed keys of `.env`) are rewritten on every start, so the release always wins. Memory, sessions and anything else the agent creates are kept.
- The agent runs as the unprivileged `hermes` user. The Hermes dashboard is not started.
- The single profile is the default Hermes profile (`HERMES_HOME` itself). There is no separate `household` profile yet; later changes can add one.

## Telegram groups

In BotFather, set **Group Privacy** to off for the bot (Bot Settings > Group Privacy), then remove the bot from the group and add it again. With privacy on, Telegram only delivers replies and `/commands` to the bot, not `@mentions`.

With privacy off, Telegram sends every message of the groups the bot is in to the add-on. The add-on only answers allowlisted users in the groups listed in `telegram_group_chats`, and only when the bot is mentioned or replied to. All other group messages are dropped without being stored or sent to the model.

## Tool boundaries

The Telegram chat has the `memory` tools and the four tools of the `household-family` server. Scheduled jobs start with `memory` only, and each job names the one household server it needs in its own `enabled_toolsets`. Terminal, code execution, files, browser, web, image generation, TTS, skills management and the Home Assistant plugin are off, approvals for unattended runs are `deny`, and lazy installs are off.

To check the effective tools of the running add-on, open a shell in the container (for example `docker exec -it addon_<repo-hash>_hermes_household sh` over SSH on the host) and run:

```sh
/command/s6-setuidgid hermes /opt/hermes/.venv/bin/python /opt/household/agent/check/effective_tools.py
```

It lists the tools of the chat and of every scheduled job, and exits with an error if anything other than memory and household tools is available. If it does, stop and fix it before applying any later change. `hermes tools list --platform telegram` shows the same toolsets without resolving the household tools.

## Household mail

Two small MCP servers, `household-intake` and `household-family` (`agent/mcp/household/`), are the only path to the bot's Gmail mailbox and the Family calendar. They run as subprocesses of Hermes, keep the Google credentials themselves (`/config/household/google-token.json`, readable only by the agent user) and never show them to the model. The Google API requests they can make are limited by an allow-list in code: there is no way to send mail, and calendar writes go only to the configured Family calendar.

- `household-intake` is used by scheduled intake jobs, which read untrusted mail. It has no tool that deletes calendar entries.
- `household-family` is used by the family chat and the daily digest.

### Scheduled jobs

`agent/cron/jobs.json` defines the jobs. At every start `sync_jobs.py` creates or updates them by name (all start with `household-`) and removes retired ones. It never touches their runtime state, so a job you pause stays paused. Where a job delivers is resolved from the options (see `maintainer_chat_id` and `telegram_home_channel`): while `shadow_mode` is on, notices go to the maintainer only.

| Job | When | What it does |
| --- | --- | --- |
| `household-mail-intake` | every 15 minutes | A script handles the mail that needs no model (duplicates, rule skips, messages over the retry limit). If nothing is left, no model is called. Otherwise it wakes the agent with only a count; the agent fetches the mail with `mail_fetch_batch`, applies the `mail-intake` skill and sends one Russian notice, or `[SILENT]`. |
| `household-due-digest` | daily 08:00 | The agent lists deadlines due in 7 days or tomorrow and reminders starting today, or stays silent. |
| `household-mail-retention` | daily 03:30 | A script (no model) moves processed mail older than `mail_retention_days` to the bin, then sends the maintainer the messages newly marked failed (sender, subject, reason), each once. Silent when there are none. |
| `household-parro` | every 15 minutes | Only with `parro_enabled`. A monitor script runs the Parro `sync` and prints a snapshot of IDs and versions. Hermes calls no model while the snapshot is unchanged. When it changed, the agent reads what is new with the `mcp-parro` tools, applies the `parro-intake` skill and sends one Russian notice, or `[SILENT]`. A failing `sync` alerts the maintainer and calls no model. |
| `household-parro-photos` | hourly (minute 7) | Only with `parro_enabled`. A script (no model) sends the queued Parro photos to the family chat as albums, with the title of their announcement as caption. Silent when the queue is empty. |

Jobs of a feature are paused while its option is off and resumed when it is on again. A job you pause by hand stays paused.

No mail text enters the scheduled prompt. Hermes scans that prompt for injection phrases and pauses the job when it finds one, so one hostile subject line would otherwise stop intake. Mail reaches the agent only as tool results, which Hermes marks as untrusted.

Personal settings live outside the repository: the calendar ID is an add-on option, and the mail rules are `household/rules.yaml` in the config folder (start from [rules.example.yaml](agent/mcp/household/rules.example.yaml)). The one-time Google authorization runs on a laptop: `python3 -m household_mcp.bootstrap --client-secret client_secret.json` from `agent/mcp/household/`, then upload the token file as `household/google-token.json`.

Day-to-day operation (shadow mode, rules, failed mail, pausing and rollback): [docs/household-mail.md](../docs/household-mail.md).

## Parro

Off by default. With `parro_enabled` on, the add-on reads the family's Parro parent account (school announcements, newsletters, calendar, chats, photos) with the unofficial `parro-api-client` library, pinned in `parro-requirements.txt` and installed in its own environment, `/opt/parro`. Reading is read-only: the library's write tools exist only behind `PARRO_ALLOW_*` switches, which are never set, and the agent gets a short include-list of read tools.

- **Credentials.** `render_config.py` writes the password to `/config/household/parro/password` (0600, agent user only). It is never put in the environment of a server, in `config.yaml` or in the log. Changing `parro_password` deletes the stored tokens, which also clears the library's "login rejected" lock. Turning Parro off removes the password and the tokens.
- **Archive.** `/media/parro` (the add-on's `media` mapping, read-write), visible in the Home Assistant media browser. Expect several GB per school year, mostly photos and videos; it is not part of the add-on backup. The library's cache is in `/config/hermes/cache/parro`, which the backup excludes.
- **Media rules.** While Parro is on, `gateway.strict` is on and `gateway.trust_recent_files` is off, with `/media/parro` as the only allowed media folder. Without both settings Hermes delivers any recently written file from anywhere.
- **Tools.** The family chat gets the `mcp-parro` toolset. `agent/check/effective_tools.py` also fails if a `parro_` tool outside the include-list is visible, if a `PARRO_ALLOW_*` variable is set, or if the `household-parro` job has any tool other than the Parro and intake tools.
- **Scripts.** `household_parro_monitor.py` runs the library's `sync`, queues new photos and prints a snapshot of IDs and versions (Hermes' monitor mode wakes the model only when it changes). `household_parro_photos.py` sends queued photos with `hermes send`, as albums, using hard links that have an image extension, because `sync` saves photos without one. Both exit non-zero when something fails, which makes Hermes alert the maintainer.

- **Jobs and skill.** `household-parro` uses the `parro-intake` skill (`agent/skills/parro-intake/`), and `household-parro-photos` the photo script. Calendar items become events with the reference `parro:<id>` (a changed item updates its entry, an item that disappeared from Parro is marked as possibly cancelled), announcements and chat messages follow the same extraction and triage rules as mail. The Parro job gets the Parro read tools and the household intake tools, no `web`, `vision` or `memory`. Mail notification emails from Parro are skipped by a rule in `rules.yaml`, see [Household mail](../docs/household-mail.md#parro-notification-emails).

## Crash recovery

The gateway runs in the foreground (`--no-supervise`), so if it crashes the container exits. Home Assistant only restarts an exited add-on when **Watchdog** is on (Info tab, off by default). The `watchdog` key in `config.yaml` is a URL health check, and this add-on has no port to check, so it is not used.

## Update and rollback

Home Assistant lists a new release under **Settings > Updates** after it refreshes the store (or after **Check for updates**). Read the changelog in the update dialog, tick **Back up before updating**, and update.

A running chat keeps the personality it started with. After an update that changes `agent/SOUL.md`, send `/new` to the bot to start a fresh session that uses the new text.

To go back, restore the add-on from the backup taken before the update, or revert the release in this repository and publish a higher version.

After a restore, Home Assistant offers the newer release again. Do not install it: publish a higher version that reverts the change in this repository first, otherwise the next update brings the problem back. Restoring replaces the whole config folder with the backup, so anything the agent stored after the backup (memory, sessions) is lost.

## Release checklist

1. Make the change in the repository.
2. Bump `version` in `hermes_household/config.yaml` and add an entry to `hermes_household/CHANGELOG.md`.
3. Run `scripts/check-identifiers.sh` and fix anything it finds. Put household-specific words (names, addresses, IDs) in `~/.config/hermes-household/identifiers.txt`, one pattern per line, outside this repository.
4. Commit and push to `main`.
5. In Home Assistant, **Check for updates**, review the changelog, and update.

## Upgrade checklist (new Hermes version)

1. Read the upstream Hermes release notes and check the config keys in `agent/hermes.template.yaml` still exist.
2. Change the pinned tag in `hermes_household/Dockerfile`.
3. Release as above.
4. After the update, run the tool listing from [Tool boundaries](#tool-boundaries) and send a message from an allowed account.
5. If something is wrong, roll back as described above.

## Development loop (optional)

`scripts/dev-sync.sh <ssh-host>` copies the add-on to `/addons/hermes_household_dev/` on the server (the local apps folder, root-owned, so the remote side runs `sudo rsync`). The Supervisor lists it as a separate local app, `local_hermes_household_dev`, after **Check for updates** (or `ha store reload`), and the production add-on is untouched. It needs the Terminal & SSH add-on with a key and passwordless `sudo`.

Install the dev copy with its own options, and give it a different Telegram bot token than production: two add-ons polling the same bot make each other fail. Remove the folder when you are done.

## Measurements

Recorded on the Dell Wyse 5070 (Celeron J4105, 8 GB):

- Build time: about 3 min 10 s for the first build (rebuilds with a warm cache take a few seconds)
- Steady-state memory: the agent process holds about 278 MB (container 254 MiB, 3% of RAM), flat over 3.5 hours of idle running with a few chat turns and no restarts. Home Assistant system monitoring showed no memory pressure.
- Nightly backups: the add-on is backed up cold, so it stops for the duration of Home Assistant's automatic backup (about 8 minutes at 05:32 here, mostly writing the image) and starts again by itself.

Parro client (added to the image, measured on an arm64 laptop; the Wyse is amd64, and wheels exist for both):

- `/opt/parro` takes 78 MB on disk. The image grows from 1111 MB to 1142 MB (compressed, `docker image inspect`), and builds in about 20 s on top of the Hermes layers.
- With `pymupdf` 2.x the same install would need about 250 MB more (`onnxruntime`, `numpy`), so `pymupdf` is pinned to 1.26.
- Not yet measured on the Wyse: the build there, and the memory of the `parro` server process.
