"""Cheap, deterministic signals about a message. They are hints for triage and inputs for rules."""

from __future__ import annotations

import re

CATEGORY_LABELS = {
    "CATEGORY_PERSONAL": "primary",
    "CATEGORY_PROMOTIONS": "promotions",
    "CATEGORY_SOCIAL": "social",
    "CATEGORY_UPDATES": "updates",
    "CATEGORY_FORUMS": "forums",
}

_MONTHS = (
    "jan(?:uari|uary)?|feb(?:ruari|ruary)?|m(?:aa)?rt|mar(?:ch)?|apr(?:il)?|mei|may|jun[ie]?|jul[iy]?|"
    "aug(?:ustus|ust)?|sep(?:t(?:ember)?)?|o[ck]t(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_WEEKDAYS = (
    "maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag|"
    "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
)
_SHORT_DAYS = "ma|di|wo|do|vr|za|zo"

_PATTERNS = [
    r"\b\d{1,2}\s*[/-]\s*\d{1,2}(?:\s*[/-]\s*\d{2,4})?\b",
    r"\b\d{1,2}\.\d{1,2}\.(?:\d{2,4})?(?!\d)",
    r"\b\d{4}-\d{2}-\d{2}\b",
    rf"\b\d{{1,2}}(?:st|nd|rd|th|e)?\s+(?:of\s+)?(?:{_MONTHS})\b",
    rf"\b(?:{_MONTHS})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?\b",
    rf"\b(?:{_WEEKDAYS})\b",
    rf"\b(?:{_SHORT_DAYS})\.?\s+\d{{1,2}}(?:\s*[/.-]\s*\d{{1,2}}|\s+(?:{_MONTHS})\b)",
    r"\b(?:morgen|overmorgen|vandaag|tomorrow|tonight|volgende\s+week|komende\s+week|next\s+week|"
    r"next\s+month|volgende\s+maand|next\s+(?:{wd}))\b".replace("{wd}", _WEEKDAYS),
    r"\b(?:week|wk)\s*\d{1,2}\b",
    r"\b(?:uiterlijk|deadline|v[oó]{2}r\s+(?:\d|{wd}|{m})|before\s+(?:\d|{wd}|{m})|"
    r"no\s+later\s+than|due\s+(?:by|on|date)|t/m|tot\s+en\s+met|until\s+(?:\d|{wd}|{m}))".replace(
        "{wd}", f"(?:{_WEEKDAYS})"
    ).replace("{m}", f"(?:{_MONTHS})"),
    r"\b\d{1,2}:\d{2}\b",
    r"\b\d{1,2}[.:]\d{2}\s*(?:uur|u|h|am|pm)\b",
    r"\b\d{1,2}\s*(?:uur|am|pm)\b",
]
_TEMPORAL = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)


def has_temporal(text: str) -> bool:
    return bool(_TEMPORAL.search(text or ""))


def gmail_category(label_ids: list[str]) -> str:
    for label in label_ids:
        if label in CATEGORY_LABELS:
            return CATEGORY_LABELS[label]
    return "unknown"


def is_bulk(headers: dict[str, str]) -> bool:
    if "list-unsubscribe" in headers:
        return True
    return headers.get("precedence", "").strip().lower() in ("bulk", "list", "junk")


def compute_signals(label_ids: list[str], headers: dict[str, str], subject: str, text: str) -> dict:
    return {
        "gmail_category": gmail_category(label_ids),
        "bulk": is_bulk(headers),
        "has_temporal": has_temporal(f"{subject}\n{text}"),
    }
