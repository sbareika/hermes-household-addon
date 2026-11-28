"""Turning a Gmail message into clean text, attachment summaries and parsed invitations."""

from __future__ import annotations

import html as htmllib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from .google import decode_b64url

MAX_TEXT = 8000
EXCERPT = 500

_BLOCK = {"p", "div", "br", "tr", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "section"}
_SKIP = {"script", "style", "head", "title"}


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self._skip += 1
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in _BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in _SKIP and self._skip:
            self._skip -= 1
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return normalize_text("".join(parser.parts))


# Marketing mail pads its preview text with invisible characters (zero-width spaces, combining
# grapheme joiners, braille blanks, soft hyphens). They would fill the excerpt and the length limit.
_PADDING = re.compile("[\u200b-\u200d\u2060\u2063\ufeff\u00ad\u034f\u2800]")
_ENTITY = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);")


def clean_plain(text: str) -> str:
    """Plain-text parts sometimes carry literal HTML entities (`&#8199;&#847;` padding, `&amp;`)."""
    if _ENTITY.search(text):
        text = htmllib.unescape(text)
    return normalize_text(text)


def normalize_text(text: str) -> str:
    text = _PADDING.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ").replace("\u2007", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


_QUOTE_HEADERS = (
    re.compile(r"^on .{0,200}wrote:?\s*$", re.I),
    re.compile(r"^op .{0,200}schreef.{0,80}:?\s*$", re.I),
    re.compile(r"^-{2,}\s*(original message|oorspronkelijk bericht)", re.I),
)
_HEADER_BLOCK = re.compile(r"^(from|van):", re.I)
_HEADER_BLOCK_NEXT = re.compile(r"^(sent|verzonden|date|datum):", re.I)


def strip_quoted(text: str) -> str:
    lines = text.split("\n")
    kept: list[str] = []
    for i, line in enumerate(lines):
        has_content = any(k.strip() for k in kept)
        pair = f"{line} {lines[i + 1]}" if i + 1 < len(lines) else line
        if has_content and (
            any(p.match(line) or p.match(pair) for p in _QUOTE_HEADERS)
            or (_HEADER_BLOCK.match(line) and any(_HEADER_BLOCK_NEXT.match(n) for n in lines[i + 1 : i + 4]))
        ):
            break
        if line.startswith(">"):
            continue
        kept.append(line)
    return normalize_text("\n".join(kept))


def truncate(text: str, limit: int = MAX_TEXT) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut + " …", True


@dataclass
class Attachment:
    name: str
    mime: str
    size: int
    attachment_id: str | None = None
    inline_data: bytes | None = None

    @property
    def summary(self) -> dict:
        return {"name": self.name, "type": self.mime, "size": self.size}

    @property
    def is_invitation(self) -> bool:
        return self.mime == "text/calendar" or self.name.lower().endswith(".ics")


@dataclass
class ParsedMessage:
    gmail_id: str
    label_ids: list[str]
    headers: dict[str, str]
    sender_name: str
    sender_address: str
    subject: str
    sent: datetime | None
    text: str = ""
    truncated: bool = False
    attachments: list[Attachment] = field(default_factory=list)

    @property
    def message_id(self) -> str:
        value = self.headers.get("message-id", "").strip()
        return value or f"<gmail:{self.gmail_id}>"

    @property
    def invitations(self) -> list[Attachment]:
        return [a for a in self.attachments if a.is_invitation]


def _decode_part(part: dict) -> bytes:
    return decode_b64url(part.get("body", {}).get("data", ""))


def _text_of(part: dict) -> str:
    raw = _decode_part(part)
    charset = "utf-8"
    for header in part.get("headers", []):
        if header["name"].lower() == "content-type":
            match = re.search(r"charset=\"?([\w-]+)", header["value"], re.I)
            if match:
                charset = match.group(1)
    try:
        return raw.decode(charset, "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")


def _walk(part: dict, plain: list[str], html: list[str], attachments: list[Attachment]) -> None:
    mime = part.get("mimeType", "")
    body = part.get("body", {})
    filename = part.get("filename") or ""
    if mime.startswith("multipart/") or part.get("parts"):
        for child in part.get("parts", []):
            _walk(child, plain, html, attachments)
        return
    if filename or body.get("attachmentId") or mime == "text/calendar":
        attachments.append(
            Attachment(
                name=filename or ("invite.ics" if mime == "text/calendar" else "attachment"),
                mime=mime,
                size=int(body.get("size", 0)),
                attachment_id=body.get("attachmentId"),
                inline_data=_decode_part(part) if body.get("data") else None,
            )
        )
        return
    if mime == "text/plain":
        plain.append(_text_of(part))
    elif mime == "text/html":
        html.append(_text_of(part))


def parse_message(msg: dict, tz: ZoneInfo) -> ParsedMessage:
    payload = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    name, address = parseaddr(headers.get("from", ""))
    sent = None
    if headers.get("date"):
        try:
            sent = parsedate_to_datetime(headers["date"]).astimezone(tz)
        except (TypeError, ValueError):
            sent = None
    if sent is None and msg.get("internalDate"):
        sent = datetime.fromtimestamp(int(msg["internalDate"]) / 1000, timezone.utc).astimezone(tz)
    plain: list[str] = []
    html: list[str] = []
    attachments: list[Attachment] = []
    _walk(payload, plain, html, attachments)
    plain_text = clean_plain("\n".join(plain))
    text = plain_text if plain_text else html_to_text("\n".join(html))
    text, truncated = truncate(strip_quoted(text))
    return ParsedMessage(
        gmail_id=msg["id"],
        label_ids=msg.get("labelIds", []),
        headers=headers,
        sender_name=name,
        sender_address=address.lower(),
        subject=headers.get("subject", "").strip(),
        sent=sent,
        text=text,
        truncated=truncated,
        attachments=attachments,
    )


def forwarding_inbox(headers: dict[str, str]) -> str:
    """The family inbox a message was forwarded from.

    Gmail forwarding adds `X-Forwarded-For: <original recipient> <forwarding target>`. The exact
    headers of the filter-based setup are confirmed in the Google setup (tasks 1.4 and 1.5).
    """
    parts = headers.get("x-forwarded-for", "").split()
    return parts[0].lower() if parts else ""


# --- iCalendar -----------------------------------------------------------------------------


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _unescape(value: str) -> str:
    return value.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def _ics_time(value: str, params: dict[str, str], tz: ZoneInfo) -> tuple[str, bool]:
    """Returns (ISO 8601 string in household time with offset or a plain date, all_day)."""
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value, "%Y%m%d").date().isoformat(), True
    if value.endswith("Z"):
        moment = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    else:
        zone = tz
        if params.get("TZID"):
            try:
                zone = ZoneInfo(params["TZID"])
            except Exception:
                zone = tz
        moment = datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=zone)
    return moment.astimezone(tz).isoformat(), False


def parse_ics(text: str, tz: ZoneInfo) -> list[dict]:
    method = None
    events: list[dict] = []
    current: dict | None = None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            current = {}
            continue
        if line == "END:VEVENT":
            if current is not None and current.get("uid"):
                current["method"] = method
                events.append(current)
            current = None
            continue
        if ":" not in line:
            continue
        head, _, value = line.partition(":")
        name, *rest = head.split(";")
        name = name.upper()
        params = dict(p.split("=", 1) for p in rest if "=" in p)
        if current is None:
            if name == "METHOD":
                method = value.strip().upper()
            continue
        try:
            if name == "UID":
                current["uid"] = value.strip()
            elif name == "SUMMARY":
                current["summary"] = _unescape(value)
            elif name == "LOCATION":
                current["location"] = _unescape(value)
            elif name == "STATUS":
                current["status"] = value.strip().upper()
            elif name == "SEQUENCE":
                current["sequence"] = int(value)
            elif name == "RRULE":
                current["recurring"] = True
            elif name == "DTSTART":
                current["start"], current["all_day"] = _ics_time(value.strip(), params, tz)
            elif name == "DTEND":
                current["end"], _ = _ics_time(value.strip(), params, tz)
        except ValueError:
            continue
    for event in events:
        # An all-day DTEND is exclusive in iCalendar; report the last day instead.
        if event.get("all_day") and event.get("end"):
            event["end"] = (date.fromisoformat(event["end"]) - timedelta(days=1)).isoformat()
    return events
