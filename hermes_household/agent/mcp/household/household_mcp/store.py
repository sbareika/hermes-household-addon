"""Local state in SQLite: decision log, retry counters, removal tombstones and the tool-call log.

Losing this file loses only the digest history and the tombstones; calendar dedup works from the
provenance stored on the calendar entries themselves.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

LOG_DAYS = 90

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    gmail_id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL,
    sender TEXT, subject TEXT, sent TEXT,
    inboxes TEXT NOT NULL DEFAULT '[]',
    rule TEXT,
    outcome TEXT, reason TEXT, confidence TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    items INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT NOT NULL, updated_at TEXT NOT NULL,
    reported TEXT
);
CREATE INDEX IF NOT EXISTS messages_message_id ON messages (message_id);
CREATE TABLE IF NOT EXISTS tombstones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_kind TEXT NOT NULL, fp TEXT, uid TEXT,
    entry_date TEXT NOT NULL, title_norm TEXT NOT NULL,
    member TEXT, payload TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS removals (ts TEXT NOT NULL);
DROP TABLE IF EXISTS calls;
"""
# Signal measurements, removed in add-on 0.3.0.
_DROPPED_COLUMNS = ("category", "bulk", "has_temporal", "would_skip")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._memory = sqlite3.connect(":memory:") if self.path == ":memory:" else None
        with self._conn() as conn:
            conn.executescript(_SCHEMA)
            present = {row["name"] for row in conn.execute("PRAGMA table_info(messages)")}
            for column in _DROPPED_COLUMNS:
                if column in present:
                    conn.execute(f"ALTER TABLE messages DROP COLUMN {column}")
            if "reported" not in present:
                conn.execute("ALTER TABLE messages ADD COLUMN reported TEXT")

    @contextmanager
    def _conn(self):
        conn = self._memory or sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            if self._memory is None:
                conn.close()

    # --- messages -----------------------------------------------------------------------

    def message(self, gmail_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM messages WHERE gmail_id = ?", (gmail_id,)).fetchone()
        return _message(row) if row else None

    def original_of(self, message_id: str, gmail_id: str) -> dict | None:
        """The earliest other record of the same original message, if any."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM messages WHERE message_id = ? AND gmail_id != ? ORDER BY first_seen, rowid LIMIT 1",
                (message_id, gmail_id),
            ).fetchone()
        return _message(row) if row else None

    def register(self, gmail_id: str, message_id: str, sender: str, subject: str, sent: str, inboxes: list[str]) -> None:
        stamp = now_iso()
        with self._conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO messages (gmail_id, message_id, sender, subject, sent, inboxes, first_seen, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (gmail_id, message_id, sender, subject, sent, json.dumps(inboxes), stamp, stamp),
            )

    def add_inbox(self, gmail_id: str, inbox: str) -> None:
        record = self.message(gmail_id)
        if record and inbox and inbox not in record["inboxes"]:
            self._update(gmail_id, inboxes=json.dumps(record["inboxes"] + [inbox]))

    def set_rule(self, gmail_id: str, rule: str | None) -> None:
        self._update(gmail_id, rule=rule)

    def bump_attempts(self, gmail_id: str) -> int:
        with self._conn() as conn:
            conn.execute(
                "UPDATE messages SET attempts = attempts + 1, updated_at = ? WHERE gmail_id = ?", (now_iso(), gmail_id)
            )
            row = conn.execute("SELECT attempts FROM messages WHERE gmail_id = ?", (gmail_id,)).fetchone()
        return row["attempts"]

    def bump_items(self, gmail_id: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE messages SET items = items + 1 WHERE gmail_id = ?", (gmail_id,))

    def set_outcome(self, gmail_id: str, outcome: str, reason: str, confidence: str | None) -> None:
        self._update(gmail_id, outcome=outcome, reason=reason, confidence=confidence)

    def unreported_failures(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE outcome = 'failed' AND reported IS NULL ORDER BY updated_at"
            ).fetchall()
        return [_message(r) for r in rows]

    def mark_reported(self, gmail_ids: list[str]) -> None:
        stamp = now_iso()
        with self._conn() as conn:
            conn.executemany("UPDATE messages SET reported = ? WHERE gmail_id = ?", [(stamp, i) for i in gmail_ids])

    def _update(self, gmail_id: str, **fields) -> None:
        columns = ", ".join(f"{k} = ?" for k in fields)
        with self._conn() as conn:
            conn.execute(
                f"UPDATE messages SET {columns}, updated_at = ? WHERE gmail_id = ?",
                (*fields.values(), now_iso(), gmail_id),
            )

    def purge_log(self, days: int = LOG_DAYS) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        with self._conn() as conn:
            deleted = conn.execute("DELETE FROM messages WHERE first_seen < ? AND outcome IS NOT NULL", (cutoff,)).rowcount
        return deleted

    # --- tombstones and removals ---------------------------------------------------------

    def add_tombstone(self, item_kind: str, fp: str, uid: str | None, entry_date: str, title_norm: str, member: str, payload: dict) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO tombstones (item_kind, fp, uid, entry_date, title_norm, member, payload, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (item_kind, fp, uid, entry_date, title_norm, member, json.dumps(payload), now_iso()),
            )
            conn.execute("INSERT INTO removals (ts) VALUES (?)", (now_iso(),))

    def tombstones_near(self, item_kind: str, around: str, days: int = 2) -> list[dict]:
        centre = date.fromisoformat(around)
        low, high = (centre - timedelta(days=days)).isoformat(), (centre + timedelta(days=days)).isoformat()
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM tombstones WHERE item_kind = ? AND entry_date BETWEEN ? AND ?", (item_kind, low, high)
            ).fetchall()
        return [dict(r) for r in rows]

    def tombstone_by_uid(self, uid: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM tombstones WHERE uid = ? LIMIT 1", (uid,)).fetchone()
        return dict(row) if row else None

    def tombstone_by_fp(self, fp: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM tombstones WHERE fp = ? LIMIT 1", (fp,)).fetchone()
        return dict(row) if row else None

    def removals_last_hour(self) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM removals WHERE ts >= ?", (cutoff,)).fetchone()[0]


def _message(row: sqlite3.Row) -> dict:
    record = dict(row)
    record["inboxes"] = json.loads(record["inboxes"])
    return record
