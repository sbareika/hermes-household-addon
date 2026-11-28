# Hermes Household Agent

A thin Home Assistant add-on that runs the upstream [Hermes Agent](https://github.com/NousResearch/hermes-agent) as a locked-down family assistant over Telegram. Nothing from upstream is forked: the `Dockerfile` starts from a pinned upstream image and only adds a start script and generic agent configuration.

- The agent only connects outward (Telegram long polling and the LLM endpoint). The add-on publishes no ports and has no Home Assistant or Supervisor API access.
- The agent has memory tools only. See [Tool boundaries](#tool-boundaries).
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
| `telegram_home_channel` | Chat ID for proactive messages (scheduled jobs). |
| `llm_base_url` | OpenAI-compatible endpoint. Default: the Gemini API. |
| `llm_api_key` | API key for that endpoint. Secret. |
| `llm_model` | Model name, for example `gemini-flash-latest` or an Azure OpenAI deployment name. |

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

The Telegram and cron toolsets are set to `memory` only. Terminal, code execution, files, browser, web, image generation, TTS, skills management and the Home Assistant plugin are off, approvals for unattended runs are `deny`, and lazy installs are off.

To check the effective tools of the running add-on, open a shell in the container (for example `docker exec -it addon_<repo-hash>_hermes_household sh` over SSH on the host) and run:

```sh
/command/s6-setuidgid hermes /opt/hermes/bin/hermes tools list --platform telegram
/command/s6-setuidgid hermes /opt/hermes/bin/hermes tools list --platform cron
```

Only `memory` may be listed as enabled. If anything else appears, stop and fix it before applying any later change.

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
