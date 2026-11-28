"""Render the Hermes config from the add-on options.

Runs as root before the upstream entrypoint. Managed files (config.yaml, SOUL.md
and the managed keys of .env) are rewritten on every start, so the add-on
release always wins; everything else in HERMES_HOME is left alone.
"""

import json
import os
import shutil
import sys
from pathlib import Path

OPTIONS = Path(os.environ.get("ADDON_OPTIONS", "/data/options.json"))
AGENT_DIR = Path(os.environ.get("ADDON_AGENT_DIR", "/opt/household/agent"))
HERMES_HOME = Path(os.environ.get("HERMES_HOME", "/config/hermes"))
HOUSEHOLD_DIR = Path(os.environ.get("HOUSEHOLD_DIR", "/config/household"))
TIMEZONE = "Europe/Amsterdam"
HERMES_UID = int(os.environ.get("HERMES_UID", "10000"))
HERMES_GID = int(os.environ.get("HERMES_GID", "10000"))

MANAGED_ENV_KEYS = (
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_ALLOWED_USERS",
    "TELEGRAM_ALLOWED_CHATS",
    "TELEGRAM_GROUP_ALLOWED_CHATS",
    "TELEGRAM_REQUIRE_MENTION",
    "TELEGRAM_OBSERVE_UNMENTIONED_GROUP_MESSAGES",
    "TELEGRAM_HOME_CHANNEL",
    "LLM_API_KEY",
)

# Telegram only restricts groups when this list is non-empty. Chat ID 0 never
# exists, so with no configured group every group is ignored.
NO_GROUPS = "0"


def fail(message: str) -> None:
    print(f"[household] ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def own(path: Path, mode: int) -> None:
    os.chown(path, HERMES_UID, HERMES_GID)
    os.chmod(path, mode)


def fix_ownership(root: Path) -> None:
    # A Home Assistant restore recreates files as root, and upstream only repairs a fixed list of
    # folders. The whole folder belongs to the agent, so hand all of it back.
    for current, dirs, files in os.walk(root):
        for name in [current, *(os.path.join(current, n) for n in dirs + files)]:
            st = os.lstat(name)
            if (st.st_uid, st.st_gid) != (HERMES_UID, HERMES_GID):
                os.lchown(name, HERMES_UID, HERMES_GID)


def csv(value) -> str:
    # The HA form delivers these options as one comma-separated string.
    parts = value.split(",") if isinstance(value, str) else value or []
    return ",".join(str(v).strip() for v in parts if str(v).strip())


def load_options() -> dict:
    try:
        return json.loads(OPTIONS.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        fail(f"cannot read add-on options from {OPTIONS}: {exc}")


def render_config(options: dict) -> str:
    text = (AGENT_DIR / "hermes.template.yaml").read_text(encoding="utf-8")
    # JSON strings are valid YAML scalars, so values cannot break the document.
    values = {
        "@@LLM_MODEL@@": json.dumps(options["llm_model"].strip()),
        "@@LLM_BASE_URL@@": json.dumps(options["llm_base_url"].strip()),
        "@@FAMILY_CALENDAR_ID@@": json.dumps(str(options.get("family_calendar_id") or "").strip()),
        "@@SHADOW_MODE@@": json.dumps("true" if options.get("shadow_mode", True) else "false"),
        "@@RETENTION_DAYS@@": json.dumps(str(int(options.get("mail_retention_days") or 60))),
    }
    for placeholder, value in values.items():
        text = text.replace(placeholder, value)
    return text


def render_env(options: dict) -> dict:
    groups = csv(options.get("telegram_group_chats")) or NO_GROUPS
    env = {
        "TELEGRAM_BOT_TOKEN": options["telegram_bot_token"].strip(),
        "TELEGRAM_ALLOWED_USERS": csv(options["telegram_allowed_users"]),
        "TELEGRAM_ALLOWED_CHATS": groups,
        "TELEGRAM_REQUIRE_MENTION": "true",
        # Group messages that do not address the bot are dropped, never stored as context.
        "TELEGRAM_OBSERVE_UNMENTIONED_GROUP_MESSAGES": "false",
        "LLM_API_KEY": options["llm_api_key"].strip(),
    }
    home = (options.get("telegram_home_channel") or "").strip()
    if home:
        env["TELEGRAM_HOME_CHANNEL"] = home
    return env


def telegram_target(chat_id: str) -> str:
    return f"telegram:{chat_id}"


def render_household_settings(options: dict) -> dict:
    """Non-secret settings for the household servers and scheduled scripts, plus where jobs deliver."""
    maintainer = str(options.get("maintainer_chat_id") or "").strip() or csv(options["telegram_allowed_users"]).split(",")[0]
    family = str(options.get("telegram_home_channel") or "").strip() or maintainer
    shadow = bool(options.get("shadow_mode", True))
    return {
        "calendar_id": str(options.get("family_calendar_id") or "").strip(),
        "shadow_mode": shadow,
        "retention_days": int(options.get("mail_retention_days") or 60),
        "timezone": TIMEZONE,
        # Trial runs report to the maintainer only; the family hears about items once writes are on.
        "notice_target": telegram_target(maintainer if shadow else family),
        "maintainer_target": telegram_target(maintainer),
    }


def install_agent_files() -> None:
    """Scripts must sit in HERMES_HOME/scripts for Hermes to run them; they are managed files."""
    scripts = HERMES_HOME / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for source in sorted((AGENT_DIR / "scripts").glob("*.py")):
        target = scripts / source.name
        shutil.copyfile(source, target)
        own(target, 0o644)
    own(scripts, 0o755)


def write_env(path: Path, managed: dict) -> None:
    kept = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.split("=", 1)[0].strip() not in MANAGED_ENV_KEYS:
                kept.append(line)
    lines = kept + [f"{key}={value}" for key, value in managed.items()]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    own(path, 0o600)


def main() -> None:
    options = load_options()
    missing = [
        key
        for key in ("telegram_bot_token", "llm_api_key", "llm_base_url", "llm_model")
        if not str(options.get(key) or "").strip()
    ]
    if not csv(options.get("telegram_allowed_users")):
        missing.append("telegram_allowed_users")
    if missing:
        fail("set these add-on options before starting: " + ", ".join(missing))

    HERMES_HOME.mkdir(parents=True, exist_ok=True)
    fix_ownership(HERMES_HOME)
    # Holds the Google token, mail rules and the household database: readable by the agent user only.
    HOUSEHOLD_DIR.mkdir(parents=True, exist_ok=True)
    fix_ownership(HOUSEHOLD_DIR)
    os.chown(HOUSEHOLD_DIR, HERMES_UID, HERMES_GID)
    os.chmod(HOUSEHOLD_DIR, 0o700)

    config = HERMES_HOME / "config.yaml"
    config.write_text(render_config(options), encoding="utf-8")
    own(config, 0o640)

    shutil.copyfile(AGENT_DIR / "SOUL.md", HERMES_HOME / "SOUL.md")
    own(HERMES_HOME / "SOUL.md", 0o644)

    settings = HOUSEHOLD_DIR / "settings.json"
    settings.write_text(json.dumps(render_household_settings(options), indent=2) + "\n", encoding="utf-8")
    own(settings, 0o600)
    install_agent_files()

    write_env(HERMES_HOME / ".env", render_env(options))
    print(f"[household] rendered configuration into {HERMES_HOME}")


if __name__ == "__main__":
    main()
