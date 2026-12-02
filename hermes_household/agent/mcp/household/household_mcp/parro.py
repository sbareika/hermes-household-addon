"""Parro: what the scheduled Parro monitor script does.

    monitor   runs the library's `sync` and prints a snapshot of the archive state

Hermes' monitor mode hashes the snapshot, skips the model when it is unchanged and shows the model a
diff when it changed. The snapshot is therefore stable (no title, no text, no run time) and holds only
what the model needs to fetch an item itself: kind, ID, version and whether it is still in Parro. A failing
`sync` is a non-zero exit, which Hermes reports to the maintainer without waking the model.

The script involves no model, so Parro text has no path to one here.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

STATE_FILE = ".sync-state.json"
STATE_FORMAT = 1
SYNC_TIMEOUT = 3000

Runner = Callable[..., subprocess.CompletedProcess]


class ParroError(Exception):
    pass


@dataclass(frozen=True)
class ParroSettings:
    username: str
    password_file: Path
    token_file: Path
    data_dir: Path
    archive_dir: Path
    bin_dir: Path

    @classmethod
    def from_env(cls, env: dict | None = None) -> ParroSettings:
        """Read `settings.json`, which the add-on writes at start for the scheduled scripts."""
        env = os.environ if env is None else env
        home = Path(env.get("HOUSEHOLD_DIR") or "/config/household")
        try:
            saved = json.loads((home / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ParroError(f"cannot read {home / 'settings.json'}: {exc}") from None
        parro = saved.get("parro") or {}
        if not parro.get("enabled"):
            raise ParroError("Parro is not enabled (add-on option parro_enabled)")
        return cls(
            username=parro["username"],
            password_file=Path(parro["password_file"]),
            token_file=Path(parro["token_file"]),
            data_dir=Path(parro["data_dir"]),
            archive_dir=Path(parro["archive_dir"]),
            bin_dir=Path(parro["bin_dir"]),
        )

    def client_env(self) -> dict:
        env = dict(os.environ)
        env.update(
            PARRO_USERNAME=self.username,
            PARRO_PASSWORD_FILE=str(self.password_file),
            PARRO_TOKEN_FILE=str(self.token_file),
            PARRO_DATA_DIR=str(self.data_dir),
            PYMUPDF_MESSAGE="fd:2",
        )
        # `sync` only reads. A write switch in this environment would change nothing, so none is passed on.
        for key in [k for k in env if k.startswith("PARRO_ALLOW_")]:
            del env[key]
        return env


def load_state(archive: Path) -> dict[str, dict]:
    """The library's `.sync-state.json` entries, keyed `<kind>:<id>`. No state yet means no entries."""
    try:
        raw = json.loads((archive / STATE_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ParroError(f"cannot read the sync state: {exc}") from None
    if raw.get("format") != STATE_FORMAT:
        # A new format after a library upgrade must be looked at, not silently misread.
        raise ParroError(f"unknown sync state format {raw.get('format')!r}; the library changed")
    return raw.get("entries") or {}


def snapshot(entries: dict[str, dict]) -> str:
    """One sorted line per archived item. Nothing from Parro's text, nothing that changes between runs."""
    lines = []
    for key in sorted(entries):
        entry = entries[key]
        lines.append(f"{key} {entry['version']} {'present' if entry.get('present', True) else 'gone'}")
    return "\n".join(lines)


def run_sync(settings: ParroSettings, runner: Runner = subprocess.run) -> None:
    command = [str(settings.bin_dir / "parro-client"), "sync", "--photos", "--to", str(settings.archive_dir), "--format", "json"]
    try:
        result = runner(command, env=settings.client_env(), capture_output=True, text=True, timeout=SYNC_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ParroError(f"parro-client sync did not finish in {SYNC_TIMEOUT} s") from None
    if result.returncode != 0:
        detail = " ".join((result.stderr or result.stdout or "").split())[:400]
        raise ParroError(f"parro-client sync failed (exit {result.returncode}): {detail}")


def monitor(settings: ParroSettings, runner: Runner = subprocess.run) -> str:
    run_sync(settings, runner)
    return snapshot(load_state(settings.archive_dir))
