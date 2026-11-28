"""The Family calendar as the shared record of household items."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from .google import CalendarApi
from .items import (
    CANCEL_PREFIX,
    DUE_LINE,
    MAX_SOURCES,
    SOURCE_LINE,
    Item,
    ItemError,
    Source,
    build_description,
    entry_times,
    entry_title,
    event_fields_hash,
    fields_hash,
    fingerprint,
    normalize_title,
    parse_item,
    provenance,
    read_provenance,
    source_lines_of,
    strip_prefixes,
    title_similarity,
)
from .settings import Settings
from .store import Store

ACTIONS = ("create", "update", "mark_cancelled", "add_source")
FAMILY_FIELDS = ("title", "start", "end", "due", "time", "location")
TOMBSTONE_SIMILARITY = 0.6


class CalendarError(Exception):
    pass


class FamilyCalendar:
    def __init__(self, calendar: CalendarApi, store: Store, settings: Settings):
        self.cal = calendar
        self.store = store
        self.settings = settings
        self.tz = settings.tz

    # --- reading ---------------------------------------------------------------------------

    def _bounds(self, first: date, last: date) -> tuple[str, str]:
        return (
            datetime.combine(first, time.min, self.tz).isoformat(),
            datetime.combine(last + timedelta(days=1), time.min, self.tz).isoformat(),
        )

    def find(self, date_from: str, date_to: str, kind: str | None = None) -> list[dict]:
        first, last = _parse_day(date_from, "date_from"), _parse_day(date_to, "date_to")
        if last < first or (last - first).days > 400:
            raise CalendarError("date_to must not be before date_from, and the range is at most 400 days")
        rows = [self._row(e) for e in self.cal.list(*self._bounds(first, last))]
        return [r for r in rows if kind is None or r["kind"] == kind]

    def _row(self, event: dict) -> dict:
        p = read_provenance(event)
        start = event.get("start", {})
        description = (event.get("description") or "").split("\n")
        return {
            "ref": p.get("ref"),
            "kind": p.get("kind", "manual"),
            "title": p.get("ttl") or event.get("summary", ""),
            "entry_title": event.get("summary", ""),
            "date": start.get("date") or start.get("dateTime", "")[:10],
            "start": start.get("dateTime") or start.get("date"),
            "end": (event.get("end") or {}).get("dateTime"),
            "due": p.get("due"),
            "lead_days": int(p["lead"]) if p.get("lead") else None,
            "amount": p.get("amt"),
            "invitation_uid": p.get("uid"),
            "possibly_cancelled": p.get("cx") == "1",
            "sources": len([s for s in p.get("src", "").split(",") if s]),
            "family_edited": bool(p) and self._family_edited(event, p),
            "summary_ru": description[0] if description else "",
        }

    def _by_ref(self, ref: str) -> dict:
        if not ref or not ref.isalnum():
            raise CalendarError("ref must be a short reference such as a3f")
        found = self.cal.list(private=[f"ref={ref.lower()}"])
        if not found:
            raise CalendarError(f"no calendar entry has reference {ref}")
        if len(found) > 1:
            raise CalendarError(f"reference {ref} is ambiguous")
        return found[0]

    @staticmethod
    def _family_edited(event: dict, p: dict) -> bool:
        return bool(p.get("fe")) or p.get("lw") != event_fields_hash(event)

    # --- sources ---------------------------------------------------------------------------

    def resolve_source(self, raw: dict | None) -> Source:
        if not isinstance(raw, dict):
            raise ItemError("source is required: {\"id\": <message id from mail_fetch_batch>}")
        system = raw.get("system") or "mail"
        if system == "mail":
            record = self.store.message(str(raw.get("id") or ""))
            if record is None:
                raise ItemError("source.id is not a message returned by mail_fetch_batch")
            return Source("mail", record["message_id"], record["sender"] or "", record["subject"] or "",
                          record["sent"] or "", ", ".join(record["inboxes"]), local_id=record["gmail_id"])
        if not raw.get("ref"):
            raise ItemError("source.ref is required for sources other than mail")
        return Source(str(system), str(raw["ref"]), str(raw.get("sender", "")), str(raw.get("subject", "")),
                      str(raw.get("date", "")), str(raw.get("inbox", "")))

    # --- writing: automatic processing -------------------------------------------------------

    def upsert(self, raw_item: dict, action: str, match_id: str | None = None) -> dict:
        if action not in ACTIONS:
            raise ItemError(f"action must be one of {', '.join(ACTIONS)}")
        if not isinstance(raw_item, dict):
            raise ItemError("item must be an object")
        source = self.resolve_source(raw_item.get("source"))
        if action in ("add_source", "mark_cancelled"):
            event = self._by_ref(match_id or "")
            return self._add_source(event, source) if action == "add_source" else self._mark_cancelled(event, source)
        item = parse_item(raw_item, source, self.tz)
        if action == "create":
            return self._create(item)
        return self._update(self._by_ref(match_id or ""), item)

    def _result(self, status: str, event: dict, p: dict | None = None, **extra) -> dict:
        p = p if p is not None else read_provenance(event)
        start = event.get("start", {})
        result = {
            "status": status,
            "ref": p.get("ref"),
            "kind": p.get("kind"),
            "title": p.get("ttl") or event.get("summary"),
            "date": start.get("date") or start.get("dateTime"),
            **extra,
        }
        if self.settings.shadow_mode and status in ("created", "updated", "cancelled_marked", "conflict", "duplicate"):
            result["shadow"] = True
        return result

    def _tombstoned(self, item: Item) -> bool:
        if item.uid and self.store.tombstone_by_uid(item.uid):
            return True
        if self.store.tombstone_by_fp(item.fingerprint):
            return True
        near = self.store.tombstones_near(item.kind, item.entry_date.isoformat())
        return any(title_similarity(item.title, t["title_norm"]) >= TOMBSTONE_SIMILARITY for t in near)

    def _create(self, item: Item) -> dict:
        if self._tombstoned(item):
            return {"status": "suppressed", "kind": item.kind, "title": item.title,
                    "reason": "a family member removed this item earlier"}
        if item.uid:
            found = self.cal.list(private=[f"uid={item.uid}"])
            if found:
                return self._update(found[0], item)
        found = self.cal.list(private=[f"fp={item.fingerprint}"])
        if found:
            return self._add_source(found[0], item.source)
        ref = self._new_ref(item.fingerprint)
        body = self._body(item, ref, [item.source.hash], [item.source.line])
        event = body if self.settings.shadow_mode else self.cal.insert(body)
        if item.source.local_id:
            self.store.bump_items(item.source.local_id)
        return self._result("created", event)

    def _new_ref(self, fp: str) -> str:
        for length in range(3, 9):
            candidate = fp[:length]
            if not self.cal.list(private=[f"ref={candidate}"]):
                return candidate
        raise CalendarError("could not allocate a reference")

    def _body(self, item: Item, ref: str, sources: list[str], source_lines: list[str], cancelled_note: str = "") -> dict:
        start, end = entry_times(item)
        cancelled = bool(cancelled_note)
        summary = entry_title(item.kind, item.title, cancelled)
        written = fields_hash(summary, start, end, item.location)
        return {
            "summary": summary,
            "description": build_description(item, source_lines[-MAX_SOURCES:], cancelled_note),
            "location": item.location,
            "start": start,
            "end": end,
            "extendedProperties": {"private": provenance(item, ref, sources, written, cancelled)},
        }

    def _update(self, event: dict, item: Item) -> dict:
        p = read_provenance(event)
        if p.get("kind") != item.kind:
            raise ItemError("an existing entry cannot change its kind")
        ref = p["ref"]
        sources = [s for s in p.get("src", "").split(",") if s]
        lines = source_lines_of(event.get("description", ""))
        if item.source.hash not in sources:
            sources.append(item.source.hash)
            lines.append(item.source.line)
        body = self._body(item, ref, sources, lines)
        changes = self._changes(event, body)
        if not changes:
            return self._add_source(event, item.source)
        if self._family_edited(event, p):
            self._record_source(event, p, item.source)
            return self._result("conflict", event, p, proposed=changes,
                                reason="a family member changed this entry; the change was not applied")
        patch = dict(body)
        patch["extendedProperties"] = {"private": {**body["extendedProperties"]["private"], "cx": None, "fe": None}}
        if not self.settings.shadow_mode:
            event = self.cal.patch(event["id"], patch)
        return self._result("updated", {**event, **patch}, changes=changes)

    @staticmethod
    def _changes(event: dict, body: dict) -> list[dict]:
        def show(value: dict | None) -> str:
            value = value or {}
            return value.get("dateTime") or value.get("date") or ""

        changes = []
        if body["summary"] != event.get("summary", ""):
            changes.append({"field": "title", "from": event.get("summary", ""), "to": body["summary"]})
        if fields_hash("", event.get("start"), None, "") != fields_hash("", body["start"], None, ""):
            changes.append({"field": "start", "from": show(event.get("start")), "to": show(body["start"])})
        if fields_hash("", None, event.get("end"), "") != fields_hash("", None, body["end"], ""):
            changes.append({"field": "end", "from": show(event.get("end")), "to": show(body["end"])})
        if (event.get("location") or "") != (body["location"] or ""):
            changes.append({"field": "location", "from": event.get("location", ""), "to": body["location"]})
        return changes

    def _record_source(self, event: dict, p: dict, source: Source) -> bool:
        sources = [s for s in p.get("src", "").split(",") if s]
        if source.hash in sources:
            return False
        sources = (sources + [source.hash])[-MAX_SOURCES:]
        lines = (source_lines_of(event.get("description", "")) + [source.line])[-MAX_SOURCES:]
        others = [line for line in (event.get("description") or "").split("\n") if not line.startswith(SOURCE_LINE)]
        description = "\n".join(others[:1] + lines + others[1:])
        if not self.settings.shadow_mode:
            self.cal.patch(event["id"], {"description": description,
                                         "extendedProperties": {"private": {"src": ",".join(sources)}}})
        return True

    def _add_source(self, event: dict, source: Source) -> dict:
        p = read_provenance(event)
        added = self._record_source(event, p, source)
        return self._result("duplicate", event, p, source_added=added)

    def _mark_cancelled(self, event: dict, source: Source) -> dict:
        p = read_provenance(event)
        if p.get("cx") == "1":
            return self._add_source(event, source)
        if self._family_edited(event, p):
            self._record_source(event, p, source)
            return self._result("conflict", event, p, reason="a family member changed this entry; it was not marked as cancelled",
                                proposed=[{"field": "possibly_cancelled", "from": False, "to": True}])
        summary = CANCEL_PREFIX + event.get("summary", "")
        parts = (event.get("description") or "").split("\n")
        note = f"⚠ Возможно отменено: «{source.subject[:100]}»"
        sources = [s for s in p.get("src", "").split(",") if s]
        lines = source_lines_of(event.get("description", ""))
        if source.hash not in sources:
            sources.append(source.hash)
            lines.append(source.line)
        rest = [x for x in parts[1:] if not x.startswith(SOURCE_LINE) and not x.startswith("⚠ Возможно отменено")]
        description = "\n".join(parts[:1] + [note] + lines[-MAX_SOURCES:] + rest)
        written = fields_hash(summary, event.get("start"), event.get("end"), event.get("location", ""))
        patch = {
            "summary": summary,
            "description": description,
            "extendedProperties": {"private": {"cx": "1", "lw": written, "src": ",".join(sources[-MAX_SOURCES:])}},
        }
        if not self.settings.shadow_mode:
            event = self.cal.patch(event["id"], patch)
        else:
            event = {**event, **patch}
        return self._result("cancelled_marked", event, p)

    # --- writing: family requests --------------------------------------------------------------

    def update_by_family(self, ref: str, fields: dict, member: str) -> dict:
        if not isinstance(fields, dict) or not fields:
            raise CalendarError("fields must name what to change: " + ", ".join(FAMILY_FIELDS))
        unknown = set(fields) - set(FAMILY_FIELDS)
        if unknown:
            raise CalendarError("unknown fields: " + ", ".join(sorted(unknown)))
        event = self._by_ref(ref)
        p = read_provenance(event)
        kind = p.get("kind")
        cancelled = p.get("cx") == "1"
        patch: dict = {}
        props: dict = {"fe": f"{member}:{date.today().isoformat()}"}
        title = " ".join(str(fields["title"]).split()) if fields.get("title") else p.get("ttl") or strip_prefixes(event["summary"])
        if fields.get("title"):
            patch["summary"] = entry_title(kind, title, cancelled)
            props["ttl"] = title
        if "location" in fields:
            patch["location"] = str(fields["location"] or "")
        if kind == "event":
            patch |= self._family_event_times(event, fields)
        elif kind in ("deadline", "reminder"):
            if fields.get("due"):
                due = _parse_day(str(fields["due"]), "due")
                shown = due - timedelta(days=int(p.get("lead", 0))) if kind == "reminder" else due
                patch["start"] = {"date": shown.isoformat()}
                patch["end"] = {"date": (shown + timedelta(days=1)).isoformat()}
                props["due"] = due.isoformat()
                patch["description"] = _set_line(event.get("description", ""), DUE_LINE, f"{DUE_LINE} {due.isoformat()}")
            if fields.get("start") or fields.get("end") or fields.get("time"):
                raise CalendarError("deadlines and reminders are moved with due, not start/end/time")
        day = (patch.get("start") or event["start"])
        key_day = (day.get("date") or day.get("dateTime", ""))[:10] if kind == "event" else props.get("due") or p.get("due")
        if key_day:
            props["fp"] = fingerprint(kind, title, key_day)
        patch["extendedProperties"] = {"private": props}
        changes = self._changes(event, {"summary": patch.get("summary", event["summary"]),
                                        "start": patch.get("start", event["start"]),
                                        "end": patch.get("end", event["end"]),
                                        "location": patch.get("location", event.get("location", ""))})
        updated = self.cal.patch(event["id"], patch)
        return {"status": "updated", "ref": p.get("ref"), "kind": kind, "title": title, "changes": changes,
                "date": (updated.get("start") or {}).get("dateTime") or (updated.get("start") or {}).get("date")}

    def _family_event_times(self, event: dict, fields: dict) -> dict:
        start, end = event["start"], event.get("end", event["start"])
        patch: dict = {}
        if fields.get("start") or fields.get("end") or fields.get("time"):
            current = start.get("dateTime")
            current_dt = datetime.fromisoformat(current).astimezone(self.tz) if current else None
            duration = (datetime.fromisoformat(end["dateTime"]) - datetime.fromisoformat(current)) if current and end.get("dateTime") else timedelta(hours=1)
            if fields.get("start"):
                new_start = _parse_when(str(fields["start"]), self.tz, "start")
            else:
                new_start = current_dt or date.fromisoformat(start["date"])
            if fields.get("time"):
                try:
                    hour, minute = map(int, str(fields["time"]).split(":"))
                except ValueError as exc:
                    raise CalendarError("time must look like 19:30") from exc
                base = new_start.date() if isinstance(new_start, datetime) else new_start
                new_start = datetime.combine(base, time(hour, minute), self.tz)
            patch["start"] = (
                {"dateTime": new_start.isoformat(), "timeZone": self.tz.key}
                if isinstance(new_start, datetime) else {"date": new_start.isoformat()}
            )
            if fields.get("end"):
                new_end = _parse_when(str(fields["end"]), self.tz, "end")
                patch["end"] = ({"dateTime": new_end.isoformat(), "timeZone": self.tz.key}
                                if isinstance(new_end, datetime) else {"date": (new_end + timedelta(days=1)).isoformat()})
            elif isinstance(new_start, datetime):
                patch["end"] = {"dateTime": (new_start + duration).isoformat(), "timeZone": self.tz.key}
            else:
                patch["end"] = {"date": (new_start + timedelta(days=1)).isoformat()}
        return patch

    def remove_by_family(self, ref: str, member: str) -> dict:
        limit = self.settings.removal_limit_per_hour
        if limit and self.store.removals_last_hour() >= limit:
            raise CalendarError(f"at most {limit} removals per hour; ask the maintainer if more are needed")
        event = self._by_ref(ref)
        p = read_provenance(event)
        kind = p.get("kind", "manual")
        start = event.get("start", {})
        entry_day = (start.get("date") or start.get("dateTime", ""))[:10]
        title = p.get("ttl") or strip_prefixes(event.get("summary", ""))
        self.cal.delete(event["id"])
        self.store.add_tombstone(kind, p.get("fp", ""), p.get("uid"), entry_day, normalize_title(title), member, event)
        return {"status": "removed", "ref": p.get("ref"), "kind": kind, "title": title, "date": entry_day}

    # --- digest ---------------------------------------------------------------------------------

    def digest_due(self, on: str) -> dict:
        today = _parse_day(on, "date")
        entries = []
        for event in self.cal.list(*self._bounds(today, today + timedelta(days=60))):
            p = read_provenance(event)
            if p.get("kind") not in ("deadline", "reminder") or p.get("cx") == "1":
                continue
            row = self._row(event)
            entry_day = date.fromisoformat(row["date"])
            due = date.fromisoformat(p["due"]) if p.get("due") else entry_day
            days_left = (due - today).days
            if p["kind"] == "deadline":
                lead = int(p.get("lead") or 7)
                if days_left not in (lead, 1):
                    continue
                reason = "due tomorrow" if days_left == 1 else f"due in {days_left} days"
            else:
                if entry_day != today:
                    continue
                reason = "reminder starts today"
            entries.append({**{k: row[k] for k in ("ref", "kind", "title", "amount", "summary_ru")},
                            "due": due.isoformat(), "days_left": days_left, "reason": reason})
        return {"date": today.isoformat(), "items": entries}


def _parse_day(value: str, name: str) -> date:
    try:
        return date.fromisoformat(value[:10])
    except ValueError as exc:
        raise CalendarError(f"{name} must be a date like 2027-02-02") from exc


def _parse_when(value: str, tz, name: str) -> date | datetime:
    if len(value) == 10:
        return _parse_day(value, name)
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise CalendarError(f"{name} must be a date or an ISO 8601 date-time") from exc
    return moment.replace(tzinfo=tz) if moment.tzinfo is None else moment.astimezone(tz)


def _set_line(description: str, prefix: str, new: str) -> str:
    lines = (description or "").split("\n")
    for i, line in enumerate(lines):
        if line.startswith(prefix):
            lines[i] = new
            return "\n".join(lines)
    return "\n".join(lines + [new])
