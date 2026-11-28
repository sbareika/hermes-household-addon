"""Household items: the schema, validation, fingerprints and their calendar representation."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

KINDS = ("event", "deadline", "reminder")
CONFIDENCE = ("high", "medium", "low")
DEFAULT_LEAD = {"deadline": 7, "reminder": 30}
PREFIX = {"event": "", "deadline": "[Deadline] ", "reminder": "[Reminder] "}
CANCEL_PREFIX = "[Possibly cancelled] "
MAX_SOURCES = 10
SOURCE_LINE = "Источник:"
DUE_LINE = "Срок:"

WEEKDAYS = {
    **{n: i for i, names in enumerate([
        ("ma", "maandag", "mon", "monday"), ("di", "dinsdag", "tue", "tues", "tuesday"),
        ("wo", "woensdag", "wed", "wednesday"), ("do", "donderdag", "thu", "thur", "thurs", "thursday"),
        ("vr", "vrijdag", "fri", "friday"), ("za", "zaterdag", "sat", "saturday"),
        ("zo", "zondag", "sun", "sunday"),
    ]) for n in names},
}
WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class ItemError(ValueError):
    """The item is invalid. The message tells the model what to fix."""


@dataclass(frozen=True)
class Source:
    system: str
    ref: str
    sender: str = ""
    subject: str = ""
    date: str = ""
    inbox: str = ""
    local_id: str = ""  # the mail intake id, used for local bookkeeping only

    @property
    def hash(self) -> str:
        return hashlib.sha256(f"{self.system}:{self.ref}".encode()).hexdigest()[:10]

    @property
    def line(self) -> str:
        subject = self.subject if len(self.subject) <= 120 else self.subject[:117] + "…"
        parts = [f"{SOURCE_LINE} {self.system}, {self.sender} — «{subject}»"]
        if self.date:
            parts.append(f"({self.date[:10]})")
        if self.inbox:
            parts.append(f"ящик: {self.inbox}")
        return " ".join(parts)


@dataclass
class Item:
    kind: str
    title: str
    summary_ru: str
    confidence: str
    source: Source
    start: date | datetime | None = None
    end: date | datetime | None = None
    due: date | None = None
    lead_days: int | None = None
    location: str = ""
    amount: str = ""
    uncertainty: str = ""
    uid: str | None = None
    tz: ZoneInfo | None = field(default=None, repr=False)

    @property
    def all_day(self) -> bool:
        return self.kind != "event" or not isinstance(self.start, datetime)

    @property
    def entry_date(self) -> date:
        """The day the calendar entry sits on."""
        if self.kind == "event":
            return self.start.date() if isinstance(self.start, datetime) else self.start
        if self.kind == "reminder":
            return self.due - timedelta(days=self.lead_days)
        return self.due

    @property
    def fingerprint(self) -> str:
        key = self.start.isoformat()[:10] if self.kind == "event" else self.due.isoformat()
        return fingerprint(self.kind, self.title, key)


def normalize_title(title: str) -> str:
    text = unicodedata.normalize("NFKD", title).lower()
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9а-яё]+", " ", text).split())


def fingerprint(kind: str, title: str, day: str) -> str:
    return hashlib.sha256(f"{kind}|{normalize_title(title)}|{day}".encode()).hexdigest()[:16]


def title_similarity(a: str, b: str) -> float:
    """Share of the shorter title's words that also appear in the other title."""
    left, right = set(normalize_title(a).split()), set(normalize_title(b).split())
    return len(left & right) / min(len(left), len(right)) if left and right else 0.0


# --- parsing -----------------------------------------------------------------------------------


def _text(raw: dict, key: str, limit: int, required: bool = False) -> str:
    value = raw.get(key)
    if value is None or value == "":
        if required:
            raise ItemError(f"{key} is required")
        return ""
    if not isinstance(value, (str, int, float)):
        raise ItemError(f"{key} must be text")
    value = " ".join(str(value).split())
    if len(value) > limit:
        raise ItemError(f"{key} is longer than {limit} characters")
    return value


def _when(value, key: str, tz: ZoneInfo) -> date | datetime:
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ItemError(f"{key} is not a valid date") from exc
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise ItemError(f"{key} must be an ISO 8601 date (2027-02-02) or date-time (2027-02-02T19:00)") from exc
    # Without an offset the time is household local time, so the model never has to work out DST.
    return moment.replace(tzinfo=tz) if moment.tzinfo is None else moment.astimezone(tz)


def parse_item(raw: dict, source: Source, tz: ZoneInfo) -> Item:
    if not isinstance(raw, dict):
        raise ItemError("item must be an object")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise ItemError(f"kind must be one of {', '.join(KINDS)}")
    confidence = raw.get("confidence") or "medium"
    if confidence not in CONFIDENCE:
        raise ItemError(f"confidence must be one of {', '.join(CONFIDENCE)}")
    item = Item(
        kind=kind,
        title=_text(raw, "title", 200, required=True),
        summary_ru=_text(raw, "summary_ru", 300, required=True),
        confidence=confidence,
        source=source,
        location=_text(raw, "location", 200),
        amount=_text(raw, "amount", 40),
        uncertainty=_text(raw, "uncertainty", 200),
        uid=_text(raw, "invitation_uid", 200) or None,
        tz=tz,
    )
    notes: list[str] = []
    if kind == "event":
        if raw.get("week_ref"):
            match = re.fullmatch(r"(\d{4})-W(\d{2})", str(raw["week_ref"]))
            if not match:
                raise ItemError("week_ref must look like 2026-W51")
            try:
                item.start = date.fromisocalendar(int(match[1]), int(match[2]), 1)
                item.end = date.fromisocalendar(int(match[1]), int(match[2]), 7)
            except ValueError as exc:
                raise ItemError("week_ref is not a valid ISO week") from exc
            item.confidence = "low"
            notes.append("only the week is known")
        else:
            if not raw.get("start"):
                raise ItemError("an event needs start (or week_ref when only the week is known)")
            item.start = _when(raw["start"], "start", tz)
            if raw.get("end"):
                item.end = _when(raw["end"], "end", tz)
                if isinstance(item.end, datetime) != isinstance(item.start, datetime):
                    raise ItemError("start and end must both be dates or both be date-times")
                if item.end < item.start:
                    raise ItemError("end is before start")
    else:
        if not raw.get("due"):
            raise ItemError(f"a {kind} needs due (the due date, YYYY-MM-DD)")
        due = _when(raw["due"], "due", tz)
        item.due = due.date() if isinstance(due, datetime) else due
        lead = raw.get("lead_days", DEFAULT_LEAD[kind])
        if isinstance(lead, bool) or not isinstance(lead, int) or not 0 <= lead <= 365:
            raise ItemError("lead_days must be a whole number of days between 0 and 365")
        item.lead_days = lead
    _weekday_guard(item, raw.get("weekday"), notes)
    if notes:
        item.uncertainty = "; ".join(filter(None, [item.uncertainty, *notes]))
    return item


def _weekday_guard(item: Item, stated, notes: list[str]) -> None:
    """A stated weekday that disagrees with the resolved date points at a date-resolution mistake."""
    if not stated:
        return
    index = WEEKDAYS.get(str(stated).strip().lower().rstrip("."))
    if index is None:
        raise ItemError("weekday must be a Dutch or English weekday name or abbreviation as written in the source")
    day = item.start if item.kind == "event" else item.due
    day = day.date() if isinstance(day, datetime) else day
    if day.weekday() != index:
        item.confidence = "low"
        notes.append(f"source says {WEEKDAY_NAMES[index]} but {day.isoformat()} is a {WEEKDAY_NAMES[day.weekday()]}")


# --- calendar representation ---------------------------------------------------------------------


def entry_title(kind: str, title: str, cancelled: bool = False) -> str:
    return (CANCEL_PREFIX if cancelled else "") + PREFIX[kind] + title


def strip_prefixes(summary: str) -> str:
    for prefix in (CANCEL_PREFIX, *PREFIX.values()):
        if prefix and summary.startswith(prefix):
            summary = summary[len(prefix):]
    return summary


def _time_body(value: date | datetime, tz: ZoneInfo) -> dict:
    if isinstance(value, datetime):
        return {"dateTime": value.isoformat(), "timeZone": tz.key}
    return {"date": value.isoformat()}


def entry_times(item: Item) -> tuple[dict, dict]:
    if item.all_day:
        first = item.entry_date
        last = item.end if item.kind == "event" and item.end else first
        last = last.date() if isinstance(last, datetime) else last
        return _time_body(first, item.tz), _time_body(last + timedelta(days=1), item.tz)
    end = item.end or item.start + timedelta(hours=1)
    return _time_body(item.start, item.tz), _time_body(end, item.tz)


def build_description(item: Item, source_lines: list[str], cancelled_note: str = "") -> str:
    lines = [item.summary_ru]
    if cancelled_note:
        lines.append(cancelled_note)
    lines += source_lines
    details = []
    if item.kind in ("deadline", "reminder"):
        details.append(f"{DUE_LINE} {item.due.isoformat()}")
    if item.amount:
        details.append(f"Сумма: {item.amount}")
    if item.location:
        details.append(f"Место: {item.location}")
    if details:
        lines.append(" · ".join(details))
    if item.confidence == "low":
        lines.append(f"⚠ Низкая достоверность: {item.uncertainty or 'проверьте дату и время'}")
    return "\n".join(lines)


def source_lines_of(description: str) -> list[str]:
    return [line for line in (description or "").split("\n") if line.startswith(SOURCE_LINE)]


# --- provenance ----------------------------------------------------------------------------------


def _utc(value: dict | None) -> str:
    if not value:
        return ""
    if "dateTime" in value:
        return "t:" + datetime.fromisoformat(value["dateTime"]).astimezone(ZoneInfo("UTC")).isoformat()
    return "d:" + value.get("date", "")


def fields_hash(summary: str, start: dict | None, end: dict | None, location: str) -> str:
    """Hash of the fields a family member may edit by hand; the family-edit guard compares it."""
    canonical = json.dumps([summary or "", _utc(start), _utc(end), location or ""], ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def event_fields_hash(event: dict) -> str:
    return fields_hash(event.get("summary", ""), event.get("start"), event.get("end"), event.get("location", ""))


def provenance(item: Item, ref: str, sources: list[str], written_hash: str, cancelled: bool = False) -> dict:
    props = {
        "v": "1",
        "ref": ref,
        "kind": item.kind,
        "ttl": item.title,
        "fp": item.fingerprint,
        "src": ",".join(sources[-MAX_SOURCES:]),
        "lw": written_hash,
    }
    if item.due:
        props["due"] = item.due.isoformat()
    if item.lead_days is not None:
        props["lead"] = str(item.lead_days)
    if item.amount:
        props["amt"] = item.amount
    if item.uid:
        props["uid"] = item.uid
    if cancelled:
        props["cx"] = "1"
    return props


def read_provenance(event: dict) -> dict:
    return dict(event.get("extendedProperties", {}).get("private", {}))
