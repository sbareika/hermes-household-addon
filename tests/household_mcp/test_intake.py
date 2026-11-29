import sqlite3

import pytest
from fakes import ics_attachment, make_message
from household_mcp.intake import PROCESSED, IntakeError
from household_mcp.settings import MAX_ATTEMPTS
from household_mcp.store import Store

DUTCH = make_message(
    "a1", subject="Ouderavond", text="Op di 2/2 om 19:00 is de ouderavond. Meld je aan vóór vrijdag.",
    date="Tue, 20 Jan 2026 08:00:00 +0100",
)


def labels(google, gmail_id):
    return google.message_labels(gmail_id)


def test_fetch_returns_new_messages_with_attribution(google, intake):
    google.add(DUTCH)
    batch = intake.fetch_batch()
    [message] = batch["messages"]
    assert message["id"] == "a1"
    assert message["forwarded_from"] == "parent@gmail.example"
    assert message["from"] == "School <info@school.example>"
    assert message["weekday"] == "Tuesday"
    assert message["excerpt"].startswith("Op di 2/2")
    assert message["attempt"] == 1


def test_already_read_mail_is_still_processed(google, intake):
    google.add(make_message("r1", labels=("INBOX",)))  # no UNREAD label
    assert [m["id"] for m in intake.fetch_batch()["messages"]] == ["r1"]


def test_same_message_forwarded_twice_is_processed_once(google, intake, store):
    google.add(make_message("f1", message_id="<same@x>", date="Fri, 27 Nov 2026 09:00:00 +0100", headers={"X-Forwarded-For": "mama@gmail.example bot@gmail.example"}))
    google.add(make_message("f2", message_id="<same@x>", date="Fri, 27 Nov 2026 09:00:05 +0100", headers={"X-Forwarded-For": "papa@gmail.example bot@gmail.example"}))
    batch = intake.fetch_batch()
    assert [m["id"] for m in batch["messages"]] == ["f1"]
    assert batch["duplicates"] == 1
    assert store.message("f2")["outcome"] == "duplicate"
    assert store.message("f1")["inboxes"] == ["mama@gmail.example", "papa@gmail.example"]
    assert PROCESSED in labels(google, "f2") and "INBOX" not in labels(google, "f2")


def test_batch_limit_and_oldest_first(google, intake, settings):
    for i in range(5):
        google.add(make_message(f"m{i}", date=f"Mon, 0{i + 1} Jan 2026 08:00:00 +0100"))
    batch = intake.fetch_batch(limit=3)
    assert [m["id"] for m in batch["messages"]] == ["m0", "m1", "m2"]
    assert batch["remaining"] == 2


def test_rule_skip_marks_message_and_hides_it(google, intake, settings, store):
    settings.rules_file.write_text("rules:\n  - id: shop\n    action: skip\n    domain: shop.example\n", encoding="utf-8")
    google.add(make_message("s1", sender="Deals <deals@shop.example>", subject="Black Friday"))
    google.add(make_message("s2"))
    batch = intake.fetch_batch()
    assert [m["id"] for m in batch["messages"]] == ["s2"]
    assert batch["skipped_by_rule"] == 1
    record = store.message("s1")
    assert (record["outcome"], record["reason"], record["rule"]) == ("skipped_rule", "rule shop", "shop")
    assert "household/outcome/skipped_rule" in labels(google, "s1")


def test_trusted_sender_is_flagged_for_extraction(google, intake, settings):
    settings.rules_file.write_text("rules:\n  - id: school\n    action: process\n    sender: '*@school.example'\n", encoding="utf-8")
    google.add(make_message("t1"))
    assert intake.fetch_batch()["messages"][0]["rule"] == "always_process"


def test_store_drops_the_old_signal_columns(tmp_path):
    path = tmp_path / "household.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE messages (gmail_id TEXT PRIMARY KEY, message_id TEXT NOT NULL, sender TEXT, subject TEXT,"
            " sent TEXT, inboxes TEXT NOT NULL DEFAULT '[]', category TEXT, bulk INTEGER, has_temporal INTEGER,"
            " rule TEXT, would_skip TEXT NOT NULL DEFAULT '[]', outcome TEXT, reason TEXT, confidence TEXT,"
            " attempts INTEGER NOT NULL DEFAULT 0, items INTEGER NOT NULL DEFAULT 0,"
            " first_seen TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO messages (gmail_id, message_id, category, bulk, has_temporal, outcome, first_seen, updated_at)"
            " VALUES ('o1', '<o1@x>', 'promotions', 1, 0, 'noise', 'x', 'x')"
        )
    store = Store(path)
    with sqlite3.connect(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
    assert not columns & {"category", "bulk", "has_temporal", "would_skip"}
    assert "reported" in columns
    assert store.message("o1")["outcome"] == "noise"


def test_content_includes_text_and_invitation(google, intake):
    invite = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:u1\nSUMMARY:Concert\nDTSTART:20261218T170000Z\nEND:VEVENT\nEND:VCALENDAR\n"
    google.add(make_message("c1", text="Zie bijlage", attachments=[ics_attachment(invite)]))
    intake.fetch_batch()
    content = intake.get_content("c1")
    assert content["text"] == "Zie bijlage"
    assert content["invitations"][0]["uid"] == "u1"
    assert content["invitations"][0]["start"] == "2026-12-18T18:00:00+01:00"


def test_content_only_for_known_messages(google, intake):
    google.add(make_message("x1"))
    with pytest.raises(IntakeError):
        intake.get_content("x1")


@pytest.mark.parametrize("outcome", ["item_created", "item_updated", "duplicate", "pointer", "noise"])
def test_mark_applies_labels_and_logs(google, intake, store, outcome):
    google.add(make_message("o1"))
    intake.fetch_batch()
    intake.mark("o1", outcome, "because", "high")
    assert {PROCESSED, f"household/outcome/{outcome}"} <= labels(google, "o1")
    assert "INBOX" not in labels(google, "o1")
    record = store.message("o1")
    assert (record["outcome"], record["reason"], record["confidence"]) == (outcome, "because", "high")
    assert intake.fetch_batch()["messages"] == []


def test_mark_rejects_unknown_outcome(google, intake):
    google.add(make_message("o2"))
    intake.fetch_batch()
    with pytest.raises(IntakeError):
        intake.mark("o2", "skipped_rule", "nope")
    with pytest.raises(IntakeError):
        intake.mark("nope", "noise", "x")


def test_failed_message_is_retried_then_marked_failed(google, intake, store):
    google.add(make_message("e1"))
    for attempt in range(1, MAX_ATTEMPTS):
        [message] = intake.fetch_batch()["messages"]
        assert message["attempt"] == attempt
        assert intake.mark("e1", "failed", "calendar down")["outcome"] == "retry"
        assert "INBOX" in labels(google, "e1")
    [message] = intake.fetch_batch()["messages"]
    assert message["attempt"] == MAX_ATTEMPTS
    assert intake.mark("e1", "failed", "calendar down")["outcome"] == "failed"
    assert "household/failed" in labels(google, "e1") and PROCESSED not in labels(google, "e1")
    assert store.message("e1")["outcome"] == "failed"


def test_message_that_never_completes_fails_after_max_runs(google, intake, store):
    google.add(make_message("e2"))
    for _ in range(MAX_ATTEMPTS):
        assert len(intake.fetch_batch()["messages"]) == 1  # the run crashed before mail_mark
    batch = intake.fetch_batch()
    assert batch["messages"] == [] and batch["failed"] == 1
    assert store.message("e2")["outcome"] == "failed"


def test_gate_prefilter_does_not_use_up_an_attempt(google, intake, store):
    google.add(make_message("g1"))
    assert intake.prefilter() == ["g1"]
    [message] = intake.fetch_batch()["messages"]
    assert message["attempt"] == 1
    assert store.message("g1")["attempts"] == 1


def test_prefilter_leaves_nothing_when_only_rule_skips_and_duplicates_arrive(google, intake, settings, store):
    settings.rules_file.write_text("rules:\n  - id: shop\n    action: skip\n    domain: shop.example\n", encoding="utf-8")
    google.add(make_message("s1", sender="Deals <deals@shop.example>"))
    google.add(make_message("d1"))
    intake.fetch_batch()
    intake.mark("d1", "noise", "x")
    google.add(make_message("d2", message_id=store.message("d1")["message_id"]))
    assert intake.prefilter() == []
    assert store.message("s1")["outcome"] == "skipped_rule"
    assert store.message("d2")["outcome"] == "duplicate"


def test_retention_trashes_old_processed_mail_and_keeps_failed(google, intake):
    google.add(make_message("old", date="Mon, 01 Jan 2024 08:00:00 +0100"))
    google.add(make_message("recent", date="Mon, 01 Jan 2099 08:00:00 +0100"))
    google.add(make_message("oldfail", date="Mon, 01 Jan 2024 09:00:00 +0100"))
    intake.fetch_batch()
    intake.mark("old", "noise", "x")
    intake.mark("recent", "noise", "x")
    for _ in range(3):
        intake.mark("oldfail", "failed", "x")
        intake.fetch_batch()
    assert intake.retention_run()["trashed"] == 1
    assert "TRASH" in google.message_labels("old")
    assert "TRASH" not in google.message_labels("recent")
    assert "TRASH" not in google.message_labels("oldfail")
