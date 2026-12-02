"""Parro: what the two scheduled Parro scripts do.

    monitor   runs the library's `sync`, queues new photos and prints a snapshot of the archive state
    photos    sends the queued photos to the family chat with `hermes send`

Hermes' monitor mode hashes the snapshot, skips the model when it is unchanged and shows the model a
diff when it changed. The snapshot is therefore stable (no title, no text, no run time) and holds only
what the model needs to fetch an item itself: kind, ID, version and whether it is still in Parro. A failing
`sync` is a non-zero exit, which Hermes reports to the maintainer without waking the model.

Neither script involves a model, so Parro text has no path to one here.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

STATE_FILE = ".sync-state.json"
STATE_FORMAT = 1
QUEUE_FILE = "photos.json"
QUEUE_FORMAT = 1
OUTBOX = "outbox"
# `sync` saves photos as <id>-<id>-attachment, without an extension. Hermes picks photo or document by
# the extension, so the photo script links each file under a name that has one.
IMAGE_TYPES = ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG\r\n\x1a\n", ".png"))
SECTION_KIND = {"announcements": "announcement", "calendar": "calendar", "chats": "chat"}
SYNC_TIMEOUT = 3000
SEND_TIMEOUT = 900
TITLE_LIMIT = 120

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
    notice_target: str

    @property
    def queue_file(self) -> Path:
        return self.token_file.parent / QUEUE_FILE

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
            notice_target=saved["notice_target"],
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


# ---------------------------------------------------------------------------------------------- state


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


# --------------------------------------------------------------------------------------- photo queue


def image_suffix(path: Path) -> str | None:
    """`.jpg` or `.png` when the file's first bytes say so, else None (a video, a PDF, a document)."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(8)
    except OSError:
        return None
    for magic, suffix in IMAGE_TYPES:
        if head.startswith(magic):
            return suffix
    return None


def find_photos(archive: Path) -> dict[str, list[str]]:
    """Photo files under `<section>/attachments/`, by item key. Paths are relative to the archive."""
    found: dict[str, list[str]] = {}
    for section, kind in SECTION_KIND.items():
        folder = archive / section / "attachments"
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            item_id = path.name.split("-", 1)[0]
            if not item_id.isdigit() or not path.is_file() or image_suffix(path) is None:
                continue
            found.setdefault(f"{kind}:{item_id}", []).append(str(path.relative_to(archive)))
    return found


def clean_title(title: str | None) -> str:
    """A caption line from a Parro title. `hermes send` reads MEDIA: and [[...]] directives out of the text and
    does not check paths, so a title must not be able to carry one."""
    text = " ".join((title or "").split())
    text = re.sub(r"(?i)media\s*:", "media ", text).replace("[[", "(").replace("]]", ")")
    return text[:TITLE_LIMIT].strip() or "Parro"


@contextmanager
def locked(queue_file: Path) -> Iterator[None]:
    """One writer at a time: the monitor job and the photo job both change the queue."""
    queue_file.parent.mkdir(parents=True, exist_ok=True)
    with open(queue_file.with_suffix(".lock"), "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def read_queue(queue_file: Path) -> dict | None:
    try:
        data = json.loads(queue_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise ParroError(f"cannot read {queue_file}: {exc}") from None
    if data.get("format") != QUEUE_FORMAT:
        raise ParroError(f"unknown photo queue format {data.get('format')!r}")
    return data


def write_queue(queue_file: Path, data: dict) -> None:
    descriptor, temporary = tempfile.mkstemp(dir=queue_file.parent, prefix=".photos-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=1, sort_keys=True)
        os.chmod(temporary, 0o600)
        os.replace(temporary, queue_file)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def update_queue(settings: ParroSettings, entries: dict[str, dict]) -> None:
    """Queue the photo files that are new since the last run.

    The first run records every existing photo as seen and queues none, so the family is not flooded with
    the whole school year. The state file does not list photo files, so they are found on disk.
    """
    photos = find_photos(settings.archive_dir)
    with locked(settings.queue_file):
        data = read_queue(settings.queue_file)
        first_run = data is None
        data = data or {"format": QUEUE_FORMAT, "seen": [], "queue": {}}
        seen = set(data["seen"])
        for key, files in photos.items():
            new = [f for f in files if f not in seen]
            if not new:
                continue
            seen.update(new)
            if first_run:
                continue
            item = data["queue"].setdefault(key, {"title": "", "files": []})
            item["title"] = clean_title((entries.get(key) or {}).get("title"))
            item["files"] = sorted({*item["files"], *new})
        data["seen"] = sorted(seen)
        write_queue(settings.queue_file, data)


def monitor(settings: ParroSettings, runner: Runner = subprocess.run) -> str:
    run_sync(settings, runner)
    entries = load_state(settings.archive_dir)
    update_queue(settings, entries)
    return snapshot(entries)


# ------------------------------------------------------------------------------------- photo delivery


def caption(title: str, count: int) -> str:
    return f"Parro · {title} · фото: {count}"


def hermes_binary() -> str:
    return os.environ.get("HOUSEHOLD_HERMES_BIN") or shutil.which("hermes") or "/opt/hermes/bin/hermes"


def link_photos(archive: Path, key: str, files: list[str]) -> tuple[Path, list[Path]]:
    """Hard links with an image extension, in the outbox of the archive. A hard link costs no disk space; a
    symlink would not help, because Hermes resolves it to the name without an extension."""
    folder = archive / OUTBOX / key.replace(":", "-")
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, mode=0o700)
    links = []
    for number, relative in enumerate(files, 1):
        source = archive / relative
        suffix = image_suffix(source)
        if suffix is None:
            continue
        link = folder / f"{number:03d}{suffix}"
        os.link(source, link)
        links.append(link)
    return folder, links


def send(settings: ParroSettings, text: str, runner: Runner) -> None:
    result = runner(
        [hermes_binary(), "send", "--to", settings.notice_target, "-q"],
        input=text, capture_output=True, text=True, timeout=SEND_TIMEOUT,
    )
    if result.returncode != 0:
        detail = " ".join((result.stderr or result.stdout or "").split())[:400]
        raise ParroError(f"hermes send failed (exit {result.returncode}): {detail}")


def deliver_photos(settings: ParroSettings, runner: Runner = subprocess.run) -> int:
    """Send each queued item as a caption and albums. An item leaves the queue only after it was sent."""
    shutil.rmtree(settings.archive_dir / OUTBOX, ignore_errors=True)
    with locked(settings.queue_file):
        data = read_queue(settings.queue_file)
    if not data or not data["queue"]:
        return 0
    sent = 0
    for key in sorted(data["queue"]):
        item = data["queue"][key]
        files = [f for f in item["files"] if (settings.archive_dir / f).is_file()]
        folder, links = link_photos(settings.archive_dir, key, files) if files else (None, [])
        try:
            if links:
                lines = [caption(item["title"] or "Parro", len(links)), *(f"MEDIA:{link}" for link in links)]
                send(settings, "\n".join(lines) + "\n", runner)
                sent += len(links)
        finally:
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)
        with locked(settings.queue_file):
            current = read_queue(settings.queue_file) or data
            entry = current["queue"].get(key)
            if entry is not None:
                # Files queued while this item was being sent stay for the next run.
                entry["files"] = [f for f in entry["files"] if f not in item["files"]]
                if not entry["files"]:
                    del current["queue"][key]
            write_queue(settings.queue_file, current)
    return sent
