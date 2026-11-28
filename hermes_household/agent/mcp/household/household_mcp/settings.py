"""Runtime settings, read from the environment the add-on passes to the servers."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

MAX_ATTEMPTS = 3


def _flag(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    home: Path
    calendar_id: str
    tz: ZoneInfo
    retention_days: int = 60
    batch_limit: int = 20
    shadow_mode: bool = True
    # 0 turns the limit off.
    removal_limit_per_hour: int = 0

    @property
    def token_file(self) -> Path:
        return self.home / "google-token.json"

    @property
    def rules_file(self) -> Path:
        return self.home / "rules.yaml"

    @property
    def db_file(self) -> Path:
        return self.home / "household.db"

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        """Environment first, then `settings.json` in the household folder (written by the add-on
        at start, so scheduled scripts get the same values as the servers), then defaults."""
        env = os.environ if env is None else env
        home = Path(env.get("HOUSEHOLD_DIR") or "/config/household")
        try:
            saved = json.loads((home / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}

        def pick(env_key: str, key: str, default):
            value = env.get(env_key)
            if value is None or not str(value).strip():
                value = saved.get(key)
            return default if value is None or str(value).strip() == "" else value

        return cls(
            home=home,
            calendar_id=str(pick("HOUSEHOLD_CALENDAR_ID", "calendar_id", "")).strip(),
            tz=ZoneInfo(str(pick("HOUSEHOLD_TZ", "timezone", "Europe/Amsterdam"))),
            retention_days=int(pick("HOUSEHOLD_RETENTION_DAYS", "retention_days", 60)),
            batch_limit=int(pick("HOUSEHOLD_BATCH_LIMIT", "batch_limit", 20)),
            shadow_mode=_flag(str(pick("HOUSEHOLD_SHADOW_MODE", "shadow_mode", "true")), True),
            removal_limit_per_hour=int(pick("HOUSEHOLD_REMOVAL_LIMIT_PER_HOUR", "removal_limit_per_hour", 0)),
        )
