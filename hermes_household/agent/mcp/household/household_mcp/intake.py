"""Mail intake: new messages, deterministic steps, content, outcome labels and retention."""

from __future__ import annotations

from .google import GmailApi
from .mailclean import (
    EXCERPT,
    ParsedMessage,
    forwarding_inbox,
    parse_ics,
    parse_message,
)
from .rules import load_rules
from .settings import MAX_ATTEMPTS, Settings
from .store import Store

PROCESSED = "household/processed"
FAILED = "household/failed"
MODEL_OUTCOMES = ("item_created", "item_updated", "duplicate", "pointer", "noise", "failed")
CONFIDENCE = ("high", "medium", "low")
MAX_INVITATIONS = 3
MAX_INVITATION_BYTES = 200_000


def _outcome_label(outcome: str) -> str:
    return f"household/outcome/{outcome}"


class IntakeError(Exception):
    pass


class Intake:
    def __init__(self, gmail: GmailApi, store: Store, settings: Settings):
        self.gmail = gmail
        self.store = store
        self.settings = settings

    # --- fetching ---------------------------------------------------------------------------

    def prefilter(self, limit: int | None = None) -> list[str]:
        """Handles everything that needs no model. Returns the IDs left for the agent, oldest first."""
        return [m.gmail_id for m, _, _ in self._prefilter(self._limit(limit), self._counts())]

    def fetch_batch(self, limit: int | None = None) -> dict:
        counts = self._counts()
        batch = []
        for message, inbox, rule_action in self._prefilter(self._limit(limit), counts):
            attempts = self.store.bump_attempts(message.gmail_id)
            batch.append(self._summary(message, inbox, rule_action, attempts))
        return {"messages": batch, **counts}

    def _limit(self, limit: int | None) -> int:
        return max(1, min(limit or self.settings.batch_limit, self.settings.batch_limit))

    @staticmethod
    def _counts() -> dict:
        return {"skipped_by_rule": 0, "duplicates": 0, "failed": 0, "remaining": 0}

    def _prefilter(self, limit: int, counts: dict) -> list[tuple[ParsedMessage, str, str | None]]:
        rules = load_rules(self.settings.rules_file)
        ids = self.gmail.list_ids(["INBOX"], limit=100)
        ids.reverse()  # the API lists newest first; take the oldest first
        pending: list[tuple[ParsedMessage, str, str | None]] = []
        for gmail_id in ids:
            if len(pending) >= limit:
                counts["remaining"] += 1
                continue
            record = self.store.message(gmail_id)
            if record and record["outcome"]:
                self._apply_labels(gmail_id, record["outcome"])  # an earlier labelling attempt did not finish
                continue
            message = parse_message(self.gmail.get(gmail_id), self.settings.tz)
            inbox = rules.inbox_name(forwarding_inbox(message.headers))
            if record is None:
                if self._register(message, inbox, counts):
                    continue
            rule = rules.decide(message.sender_address, message.subject)
            self.store.set_rule(gmail_id, rule.id if rule else None)
            if rule and rule.action == "skip":
                self._finish(gmail_id, "skipped_rule", f"rule {rule.id}", "high")
                counts["skipped_by_rule"] += 1
                continue
            if record and record["attempts"] >= MAX_ATTEMPTS:
                self._finish(gmail_id, "failed", f"not completed in {MAX_ATTEMPTS} runs", "high")
                counts["failed"] += 1
                continue
            pending.append((message, inbox, rule.action if rule else None))
        return pending

    def _register(self, message: ParsedMessage, inbox: str, counts: dict) -> bool:
        """Records a new message. Returns True when it is a copy of one already known."""
        sent = message.sent.isoformat() if message.sent else ""
        original = self.store.original_of(message.message_id, message.gmail_id)
        self.store.register(
            message.gmail_id, message.message_id, message.sender_address, message.subject, sent,
            [inbox] if inbox else [],
        )
        if original is None:
            return False
        self.store.add_inbox(original["gmail_id"], inbox)
        self._finish(message.gmail_id, "duplicate", f"same Message-ID as {original['gmail_id']}", "high")
        counts["duplicates"] += 1
        return True

    @staticmethod
    def _summary(message: ParsedMessage, inbox: str, rule_action: str | None, attempt: int) -> dict:
        sender = f"{message.sender_name} <{message.sender_address}>" if message.sender_name else message.sender_address
        return {
            "id": message.gmail_id,
            "from": sender,
            "subject": message.subject,
            "date": message.sent.isoformat() if message.sent else None,
            "weekday": message.sent.strftime("%A") if message.sent else None,
            "forwarded_from": inbox,
            "excerpt": " ".join(message.text.split())[:EXCERPT],
            "attachments": [a.summary for a in message.attachments],
            "has_invitation": bool(message.invitations),
            "rule": "always_process" if rule_action == "process" else None,
            "attempt": attempt,
        }

    # --- content ----------------------------------------------------------------------------

    def get_content(self, gmail_id: str) -> dict:
        record = self.store.message(gmail_id)
        if record is None:
            raise IntakeError("unknown message id; only messages returned by mail_fetch_batch can be read")
        message = parse_message(self.gmail.get(gmail_id), self.settings.tz)
        invitations: list[dict] = []
        for attachment in message.invitations[:MAX_INVITATIONS]:
            data = attachment.inline_data
            if data is None and attachment.attachment_id and attachment.size <= MAX_INVITATION_BYTES:
                data = self.gmail.attachment(gmail_id, attachment.attachment_id)
            if data:
                invitations += parse_ics(data.decode("utf-8", "replace"), self.settings.tz)
        return {
            "id": gmail_id,
            "from": message.sender_address,
            "subject": message.subject,
            "date": message.sent.isoformat() if message.sent else None,
            "weekday": message.sent.strftime("%A") if message.sent else None,
            "forwarded_from": record["inboxes"][0] if record["inboxes"] else "",
            "text": message.text,
            "truncated": message.truncated,
            "invitations": invitations,
            "attachments": [a.summary for a in message.attachments],
        }

    # --- outcome ----------------------------------------------------------------------------

    def mark(self, gmail_id: str, outcome: str, reason: str, confidence: str = "medium") -> dict:
        if outcome not in MODEL_OUTCOMES:
            raise IntakeError(f"outcome must be one of {', '.join(MODEL_OUTCOMES)}")
        if confidence not in CONFIDENCE:
            raise IntakeError(f"confidence must be one of {', '.join(CONFIDENCE)}")
        record = self.store.message(gmail_id)
        if record is None:
            raise IntakeError("unknown message id")
        if record["outcome"]:
            return {"id": gmail_id, "outcome": record["outcome"], "note": "already marked"}
        reason = " ".join(reason.split())[:300]
        if outcome == "failed" and record["attempts"] < MAX_ATTEMPTS:
            return {"id": gmail_id, "outcome": "retry", "attempt": record["attempts"], "max_attempts": MAX_ATTEMPTS}
        self._finish(gmail_id, outcome, reason, confidence)
        return {"id": gmail_id, "outcome": outcome}

    def _finish(self, gmail_id: str, outcome: str, reason: str, confidence: str | None) -> None:
        self._apply_labels(gmail_id, outcome)
        self.store.set_outcome(gmail_id, outcome, reason, confidence)

    def _apply_labels(self, gmail_id: str, outcome: str) -> None:
        main = FAILED if outcome == "failed" else PROCESSED
        add = [self.gmail.ensure_label(main), self.gmail.ensure_label(_outcome_label(outcome))]
        self.gmail.modify(gmail_id, add=add, remove=["INBOX"])

    # --- retention --------------------------------------------------------------------------

    def retention_run(self) -> dict:
        processed = self.gmail.label_ids().get(PROCESSED)
        trashed = 0
        if processed:
            ids = self.gmail.list_ids([processed], query=f"older_than:{self.settings.retention_days}d", limit=500)
            for gmail_id in ids:
                self.gmail.trash(gmail_id)
                trashed += 1
        return {"trashed": trashed, "log_rows_purged": self.store.purge_log()}
