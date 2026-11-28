"""Google API access: token handling, a strict request allow-list, and thin Gmail/Calendar wrappers.

The allow-list is the hard boundary of what the agent can do. There is no route for sending mail,
and calendar routes exist only for the one configured Family calendar.
"""

from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

GMAIL_HOST = "https://gmail.googleapis.com"
CALENDAR_HOST = "https://www.googleapis.com"
TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPES = (
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/calendar.events",
)

_GMAIL = "/gmail/v1/users/me"
_GMAIL_ROUTES = (
    ("GET", re.compile(rf"^{_GMAIL}/messages$")),
    ("GET", re.compile(rf"^{_GMAIL}/messages/[A-Za-z0-9]+$")),
    ("GET", re.compile(rf"^{_GMAIL}/messages/[A-Za-z0-9]+/attachments/[^/]+$")),
    ("POST", re.compile(rf"^{_GMAIL}/messages/[A-Za-z0-9]+/(modify|trash)$")),
    ("GET", re.compile(rf"^{_GMAIL}/labels$")),
    ("POST", re.compile(rf"^{_GMAIL}/labels$")),
)


class ForbiddenRequest(Exception):
    """The request is outside what the household servers are allowed to do."""


class GoogleError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"Google API error {status}: {message}")
        self.status = status


def check_request(method: str, path: str, calendar_id: str) -> None:
    path = urllib.parse.unquote(path)
    for allowed_method, pattern in _GMAIL_ROUTES:
        if method == allowed_method and pattern.match(path):
            return
    if calendar_id:
        events = f"/calendar/v3/calendars/{calendar_id}/events"
        if path == events and method in ("GET", "POST"):
            return
        if path.startswith(events + "/") and "/" not in path[len(events) + 1 :]:
            if method in ("GET", "PATCH", "DELETE"):
                return
    raise ForbiddenRequest(f"{method} {path} is not allowed")


class Transport:
    """Checks every request against the allow-list, then hands it to `_send`."""

    def __init__(self, calendar_id: str):
        self.calendar_id = calendar_id

    def request(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
        check_request(method, path, self.calendar_id)
        return self._send(method, path, params or {}, body)

    def _send(self, method: str, path: str, params: dict, body: dict | None) -> dict:
        raise NotImplementedError


class TokenSource:
    """Holds the refresh token and mints short-lived access tokens."""

    def __init__(self, token_file: Path, opener=urllib.request.urlopen, clock=time.time):
        self.token_file = Path(token_file)
        self._open = opener
        self._clock = clock
        self._access: str | None = None
        self._expires = 0.0

    def _load(self) -> dict:
        try:
            data = json.loads(self.token_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise GoogleError(0, f"cannot read {self.token_file}: {exc}") from exc
        for key in ("client_id", "client_secret", "refresh_token"):
            if not data.get(key):
                raise GoogleError(0, f"{self.token_file} has no {key}")
        return data

    def access_token(self) -> str:
        if self._access and self._clock() < self._expires - 60:
            return self._access
        data = self._load()
        form = urllib.parse.urlencode(
            {
                "grant_type": "refresh_token",
                "refresh_token": data["refresh_token"],
                "client_id": data["client_id"],
                "client_secret": data["client_secret"],
            }
        ).encode()
        request = urllib.request.Request(data.get("token_uri") or TOKEN_URI, data=form, method="POST")
        try:
            with self._open(request, timeout=30) as response:
                reply = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raise GoogleError(exc.code, "token refresh was refused; authorize again") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise GoogleError(0, f"token refresh failed: {exc}") from exc
        self._access = reply["access_token"]
        self._expires = self._clock() + float(reply.get("expires_in", 3600))
        if reply.get("refresh_token") and reply["refresh_token"] != data["refresh_token"]:
            data["refresh_token"] = reply["refresh_token"]
            write_private_json(self.token_file, data)
        return self._access


def write_private_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


class GoogleHttp(Transport):
    def __init__(self, calendar_id: str, tokens: TokenSource, opener=urllib.request.urlopen, sleep=time.sleep):
        super().__init__(calendar_id)
        self.tokens = tokens
        self._open = opener
        self._sleep = sleep

    def _send(self, method, path, params, body):
        host = GMAIL_HOST if path.startswith("/gmail/") else CALENDAR_HOST
        query = urllib.parse.urlencode(params, doseq=True)
        url = host + urllib.parse.quote(path, safe="/@") + (f"?{query}" if query else "")
        payload = json.dumps(body).encode() if body is not None else None
        for attempt in range(3):
            request = urllib.request.Request(url, data=payload, method=method)
            request.add_header("Authorization", f"Bearer {self.tokens.access_token()}")
            if payload is not None:
                request.add_header("Content-Type", "application/json")
            try:
                with self._open(request, timeout=30) as response:
                    raw = response.read()
                return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                    self._sleep(2**attempt)
                    continue
                detail = exc.read().decode("utf-8", "replace")[:300]
                raise GoogleError(exc.code, detail) from exc
            except (urllib.error.URLError, OSError) as exc:
                if attempt < 2:
                    self._sleep(2**attempt)
                    continue
                raise GoogleError(0, f"network error: {exc}") from exc
        raise GoogleError(0, "unreachable")


class GmailApi:
    def __init__(self, transport: Transport):
        self.t = transport
        self._labels: dict[str, str] | None = None

    def list_ids(self, label_ids: list[str], query: str | None = None, limit: int = 100) -> list[str]:
        ids: list[str] = []
        token = None
        while len(ids) < limit:
            params = {"labelIds": label_ids, "maxResults": min(100, limit - len(ids))}
            if query:
                params["q"] = query
            if token:
                params["pageToken"] = token
            page = self.t.request("GET", f"{_GMAIL}/messages", params)
            ids += [m["id"] for m in page.get("messages", [])]
            token = page.get("nextPageToken")
            if not token:
                break
        return ids[:limit]

    def get(self, message_id: str) -> dict:
        return self.t.request("GET", f"{_GMAIL}/messages/{message_id}", {"format": "full"})

    def attachment(self, message_id: str, attachment_id: str) -> bytes:
        data = self.t.request("GET", f"{_GMAIL}/messages/{message_id}/attachments/{attachment_id}")
        return decode_b64url(data.get("data", ""))

    def label_ids(self) -> dict[str, str]:
        if self._labels is None:
            reply = self.t.request("GET", f"{_GMAIL}/labels")
            self._labels = {label["name"]: label["id"] for label in reply.get("labels", [])}
        return self._labels

    def ensure_label(self, name: str) -> str:
        labels = self.label_ids()
        if name not in labels:
            created = self.t.request(
                "POST",
                f"{_GMAIL}/labels",
                body={"name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
            )
            labels[name] = created["id"]
        return labels[name]

    def modify(self, message_id: str, add: list[str], remove: list[str]) -> None:
        self.t.request(
            "POST",
            f"{_GMAIL}/messages/{message_id}/modify",
            body={"addLabelIds": add, "removeLabelIds": remove},
        )

    def trash(self, message_id: str) -> None:
        self.t.request("POST", f"{_GMAIL}/messages/{message_id}/trash")


def decode_b64url(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


class CalendarApi:
    """The Family calendar. The calendar ID is fixed at construction and never a parameter."""

    def __init__(self, transport: Transport, calendar_id: str):
        self.t = transport
        self.base = f"/calendar/v3/calendars/{calendar_id}/events"

    def list(self, time_min: str | None = None, time_max: str | None = None, private: list[str] | None = None) -> list[dict]:
        params: dict = {"maxResults": 250, "singleEvents": "true", "showDeleted": "false"}
        if time_min:
            params["timeMin"] = time_min
        if time_max:
            params["timeMax"] = time_max
        if time_min or time_max:
            params["orderBy"] = "startTime"
        if private:
            params["privateExtendedProperty"] = private
        events: list[dict] = []
        while True:
            page = self.t.request("GET", self.base, params)
            events += page.get("items", [])
            if not page.get("nextPageToken"):
                return events
            params["pageToken"] = page["nextPageToken"]

    def get(self, event_id: str) -> dict:
        return self.t.request("GET", f"{self.base}/{event_id}")

    def insert(self, body: dict) -> dict:
        return self.t.request("POST", self.base, body=body)

    def patch(self, event_id: str, body: dict) -> dict:
        return self.t.request("PATCH", f"{self.base}/{event_id}", body=body)

    def delete(self, event_id: str) -> None:
        self.t.request("DELETE", f"{self.base}/{event_id}")
