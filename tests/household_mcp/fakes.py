"""In-memory stand-ins for the Gmail and Calendar REST APIs, behind the real request allow-list."""

from __future__ import annotations

import base64
import copy
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from household_mcp.google import GoogleError, Transport

TZ = ZoneInfo("Europe/Amsterdam")


def b64(text: str | bytes) -> str:
    raw = text.encode() if isinstance(text, str) else text
    return base64.urlsafe_b64encode(raw).decode()


def make_message(
    gmail_id: str,
    sender: str = "School <info@school.example>",
    subject: str = "Hello",
    date: str = "Fri, 27 Nov 2026 09:00:00 +0100",
    text: str | None = "Hello",
    html: str | None = None,
    labels: tuple[str, ...] = ("INBOX", "UNREAD", "CATEGORY_PERSONAL"),
    headers: dict[str, str] | None = None,
    attachments: list[dict] | None = None,
    message_id: str | None = None,
) -> dict:
    hdrs = {
        "From": sender,
        "Subject": subject,
        "Date": date,
        "Message-ID": message_id or f"<{gmail_id}@mail.example>",
        "X-Forwarded-For": "parent@gmail.example bot@gmail.example",
        **(headers or {}),
    }
    parts = []
    if text is not None:
        parts.append({"mimeType": "text/plain", "body": {"data": b64(text), "size": len(text)}})
    if html is not None:
        parts.append({"mimeType": "text/html", "body": {"data": b64(html), "size": len(html)}})
    parts += attachments or []
    internal = int(datetime.strptime(date, "%a, %d %b %Y %H:%M:%S %z").timestamp() * 1000)
    return {
        "id": gmail_id,
        "labelIds": list(labels),
        "internalDate": str(internal),
        "payload": {
            "mimeType": "multipart/mixed",
            "headers": [{"name": k, "value": v} for k, v in hdrs.items()],
            "parts": parts,
        },
    }


def ics_attachment(text: str, filename: str = "invite.ics") -> dict:
    return {
        "mimeType": "text/calendar",
        "filename": filename,
        "body": {"data": b64(text), "size": len(text)},
    }


class FakeGoogle(Transport):
    def __init__(self, calendar_id: str = "family@group.calendar.example"):
        super().__init__(calendar_id)
        self.messages: dict[str, dict] = {}
        self.labels: dict[str, str] = {"INBOX": "INBOX", "TRASH": "TRASH"}
        self.events: dict[str, dict] = {}
        self.requests: list[tuple[str, str]] = []
        self._event_counter = 0

    def add(self, message: dict) -> dict:
        self.messages[message["id"]] = message
        return message

    def label_name(self, label_id: str) -> str:
        return next(name for name, ident in self.labels.items() if ident == label_id)

    def message_labels(self, gmail_id: str) -> set[str]:
        return {self.label_name(i) if i in self.labels.values() else i for i in self.messages[gmail_id]["labelIds"]}

    # --- routing -----------------------------------------------------------------------------

    def _send(self, method, path, params, body):
        self.requests.append((method, path))
        if path.startswith("/gmail/v1/users/me/"):
            return self._gmail(method, path.removeprefix("/gmail/v1/users/me/"), params, body)
        return self._calendar(method, path, params, body)

    def _gmail(self, method, path, params, body):
        if path == "messages":
            wanted = params.get("labelIds", [])
            query = params.get("q", "")
            found = []
            for message in self.messages.values():
                if "TRASH" in message["labelIds"] or not all(w in message["labelIds"] for w in wanted):
                    continue
                match = re.search(r"older_than:(\d+)d", query)
                if match:
                    age = (datetime.now(timezone.utc).timestamp() * 1000 - int(message["internalDate"])) / 86_400_000
                    if age < int(match[1]):
                        continue
                found.append(message)
            found.sort(key=lambda m: -int(m["internalDate"]))
            return {"messages": [{"id": m["id"]} for m in found[: params.get("maxResults", 100)]]}
        if path == "labels":
            if method == "POST":
                ident = f"Label_{len(self.labels)}"
                self.labels[body["name"]] = ident
                return {"id": ident, "name": body["name"]}
            return {"labels": [{"id": i, "name": n} for n, i in self.labels.items()]}
        match = re.fullmatch(r"messages/(\w+)(?:/(modify|trash|attachments/(.+)))?", path)
        message = self.messages.get(match[1]) if match else None
        if message is None:
            raise GoogleError(404, "not found")
        if match[2] == "modify":
            ids = set(message["labelIds"]) | set(body["addLabelIds"])
            message["labelIds"] = sorted(ids - set(body["removeLabelIds"]))
            return {}
        if match[2] == "trash":
            message["labelIds"] = sorted((set(message["labelIds"]) | {"TRASH"}) - {"INBOX"})
            return {}
        return copy.deepcopy(message)

    def _calendar(self, method, path, params, body):
        base = f"/calendar/v3/calendars/{self.calendar_id}/events"
        if path == base and method == "POST":
            self._event_counter += 1
            event = {**copy.deepcopy(body), "id": f"ev{self._event_counter}"}
            self.events[event["id"]] = event
            return copy.deepcopy(event)
        if path == base:
            return {"items": [copy.deepcopy(e) for e in self._listed(params)]}
        event_id = path.rsplit("/", 1)[1]
        event = self.events.get(event_id)
        if event is None:
            raise GoogleError(404, "not found")
        if method == "DELETE":
            del self.events[event_id]
            return {}
        if method == "PATCH":
            for key, value in body.items():
                if key == "extendedProperties":
                    private = event.setdefault("extendedProperties", {}).setdefault("private", {})
                    for k, v in value.get("private", {}).items():
                        if v is None:
                            private.pop(k, None)
                        else:
                            private[k] = v
                else:
                    event[key] = copy.deepcopy(value)
        return copy.deepcopy(event)

    @staticmethod
    def _moment(value: dict) -> datetime:
        if "dateTime" in value:
            return datetime.fromisoformat(value["dateTime"])
        return datetime.fromisoformat(value["date"]).replace(tzinfo=TZ)

    def _listed(self, params):
        low = datetime.fromisoformat(params["timeMin"]) if "timeMin" in params else None
        high = datetime.fromisoformat(params["timeMax"]) if "timeMax" in params else None
        wanted = dict(p.split("=", 1) for p in params.get("privateExtendedProperty", []))
        result = []
        for event in self.events.values():
            private = event.get("extendedProperties", {}).get("private", {})
            if any(private.get(k) != v for k, v in wanted.items()):
                continue
            if low and self._moment(event["end"]) <= low:
                continue
            if high and self._moment(event["start"]) >= high:
                continue
            result.append(event)
        return sorted(result, key=lambda e: self._moment(e["start"]))
