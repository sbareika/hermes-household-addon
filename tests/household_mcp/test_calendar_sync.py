from datetime import date, timedelta

import pytest
from household_mcp.calendar_sync import CalendarError
from household_mcp.items import ItemError, read_provenance

SIGNALS = {"gmail_category": "primary", "bulk": False, "has_temporal": True}


@pytest.fixture
def mails(store):
    def add(gmail_id, subject="Ouderavond", inbox="mama"):
        store.register(gmail_id, f"<{gmail_id}@x>", "info@school.example", subject, "2026-01-20T08:00:00+01:00", [inbox], SIGNALS)
        return {"id": gmail_id}

    return add


def event_item(source, **fields):
    return {"kind": "event", "title": "Kerstviering", "summary_ru": "Рождественский праздник",
            "start": "2026-12-18T18:00:00+01:00", "source": source, **fields}


def deadline_item(source, **fields):
    return {"kind": "deadline", "title": "Schoolreisje betalen", "summary_ru": "Оплатить поездку", "due": "2027-01-15",
            "amount": "€45", "source": source, **fields}


def only_event(google):
    [event] = google.events.values()
    return event


def test_new_item_is_created_without_confirmation(google, calendar, mails):
    result = calendar.upsert(event_item(mails("g1")), "create")
    assert result["status"] == "created" and result["kind"] == "event"
    assert len(google.events) == 1
    assert only_event(google)["summary"] == "Kerstviering"


def test_reminder_email_for_existing_event_only_adds_a_source(google, calendar, mails):
    calendar.upsert(event_item(mails("g1")), "create")
    result = calendar.upsert(event_item(mails("g2", subject="Herinnering: morgen Kerstviering")), "create")
    assert result["status"] == "duplicate" and result["source_added"] is True
    event = only_event(google)
    assert len(google.events) == 1
    assert len(read_provenance(event)["src"].split(",")) == 2
    assert event["description"].count("Источник:") == 2
    assert calendar.upsert(event_item(mails("g2")), "create")["source_added"] is False


def test_same_message_is_not_recorded_twice(google, calendar, mails):
    calendar.upsert(event_item(mails("g1")), "create")
    again = calendar.upsert(event_item(mails("g1")), "create")
    assert again["status"] == "duplicate" and again["source_added"] is False
    assert len(google.events) == 1


def test_invitation_uid_updates_instead_of_creating(google, calendar, mails):
    calendar.upsert(event_item(mails("g1"), invitation_uid="uid-1"), "create")
    moved = calendar.upsert(
        event_item(mails("g2"), invitation_uid="uid-1", start="2026-12-18T19:00:00+01:00"), "create"
    )
    assert moved["status"] == "updated"
    assert moved["changes"][0] == {"field": "start", "from": "2026-12-18T18:00:00+01:00", "to": "2026-12-18T19:00:00+01:00"}
    assert len(google.events) == 1
    assert only_event(google)["start"]["dateTime"] == "2026-12-18T19:00:00+01:00"


def test_update_moves_an_event(google, calendar, mails):
    ref = calendar.upsert(event_item(mails("g1")), "create")["ref"]
    result = calendar.upsert(event_item(mails("g2"), start="2026-12-19T18:00:00+01:00"), "update", ref)
    assert result["status"] == "updated" and result["ref"] == ref
    assert only_event(google)["start"]["dateTime"] == "2026-12-19T18:00:00+01:00"
    assert read_provenance(only_event(google))["ref"] == ref


def test_update_without_changes_is_a_duplicate(google, calendar, mails):
    ref = calendar.upsert(event_item(mails("g1")), "create")["ref"]
    assert calendar.upsert(event_item(mails("g2")), "update", ref)["status"] == "duplicate"


def test_family_edit_is_not_overwritten(google, calendar, mails):
    ref = calendar.upsert(event_item(mails("g1")), "create")["ref"]
    only_event(google)["start"] = {"dateTime": "2026-12-18T18:30:00+01:00", "timeZone": "Europe/Amsterdam"}  # edited in the calendar app
    [row] = calendar.find("2026-12-18", "2026-12-18")
    assert row["family_edited"] is True
    result = calendar.upsert(event_item(mails("g2"), start="2026-12-18T20:00:00+01:00"), "update", ref)
    assert result["status"] == "conflict" and result["proposed"][0]["field"] == "start"
    assert only_event(google)["start"]["dateTime"] == "2026-12-18T18:30:00+01:00"
    assert len(read_provenance(only_event(google))["src"].split(",")) == 2


def test_cancellation_marks_but_never_deletes(google, calendar, mails):
    ref = calendar.upsert(event_item(mails("g1")), "create")["ref"]
    result = calendar.upsert({"source": mails("g2", subject="Kerstviering gaat niet door")}, "mark_cancelled", ref)
    assert result["status"] == "cancelled_marked"
    event = only_event(google)
    assert event["summary"] == "[Possibly cancelled] Kerstviering"
    assert "Возможно отменено" in event["description"]
    assert not any(method == "DELETE" for method, _ in google.requests)
    [row] = calendar.find("2026-12-18", "2026-12-18")
    assert row["possibly_cancelled"] is True and row["family_edited"] is False
    assert calendar.upsert({"source": mails("g3")}, "mark_cancelled", ref)["status"] == "duplicate"


def test_automatic_update_clears_the_cancelled_mark(google, calendar, mails):
    ref = calendar.upsert(event_item(mails("g1")), "create")["ref"]
    calendar.upsert({"source": mails("g2")}, "mark_cancelled", ref)
    result = calendar.upsert(event_item(mails("g3")), "update", ref)
    assert result["status"] == "updated"
    assert only_event(google)["summary"] == "Kerstviering"


def test_removed_item_is_not_recreated(google, calendar, mails, store):
    ref = calendar.upsert(event_item(mails("g1"), invitation_uid="uid-9"), "create")["ref"]
    assert calendar.remove_by_family(ref, "papa")["status"] == "removed"
    assert google.events == {}
    for fields in ({}, {"invitation_uid": "uid-9", "title": "Totaal anders"}, {"title": "Kerstviering groep 4"}):
        result = calendar.upsert(event_item(mails("g2", subject="Herinnering"), **fields), "create")
        assert result["status"] == "suppressed", fields
    assert google.events == {}
    other_day = calendar.upsert(event_item(mails("g3"), start="2027-03-01T18:00:00+01:00"), "create")
    assert other_day["status"] == "created"


def test_removal_limit(google, calendar, mails, settings, store):
    from dataclasses import replace

    calendar.settings = replace(settings, removal_limit_per_hour=1)
    refs = [calendar.upsert(event_item(mails(f"g{i}"), title=f"Item {i}"), "create")["ref"] for i in range(2)]
    calendar.remove_by_family(refs[0], "papa")
    with pytest.raises(CalendarError):
        calendar.remove_by_family(refs[1], "papa")
    assert len(google.events) == 1


def test_family_time_correction_is_recorded_as_family_edit(google, calendar, mails):
    ref = calendar.upsert(event_item(mails("g1")), "create")["ref"]
    result = calendar.update_by_family(ref, {"time": "19:30"}, "mama")
    assert result["changes"][0]["to"] == "2026-12-18T19:30:00+01:00"
    event = only_event(google)
    assert event["start"]["dateTime"] == "2026-12-18T19:30:00+01:00"
    assert event["end"]["dateTime"] == "2026-12-18T20:30:00+01:00"
    assert read_provenance(event)["fe"].startswith("mama:")
    conflict = calendar.upsert(event_item(mails("g2"), start="2026-12-18T20:00:00+01:00"), "update", ref)
    assert conflict["status"] == "conflict"
    assert event["start"]["dateTime"] == "2026-12-18T19:30:00+01:00"


def test_family_can_rename_and_move_a_deadline(google, calendar, mails):
    ref = calendar.upsert(deadline_item(mails("g1")), "create")["ref"]
    calendar.update_by_family(ref, {"title": "Betalen schoolreisje", "due": "2027-01-20"}, "papa")
    event = only_event(google)
    assert event["summary"] == "[Deadline] Betalen schoolreisje"
    assert event["start"] == {"date": "2027-01-20"}
    assert "Срок: 2027-01-20" in event["description"]
    assert read_provenance(event)["due"] == "2027-01-20"


def test_family_update_validates_fields(google, calendar, mails):
    ref = calendar.upsert(event_item(mails("g1")), "create")["ref"]
    for fields in ({}, {"colour": "red"}, {"time": "late"}):
        with pytest.raises(CalendarError):
            calendar.update_by_family(ref, fields, "mama")
    with pytest.raises(CalendarError):
        calendar.update_by_family("zzzz", {"title": "x"}, "mama")


def test_digest_selects_items_to_nudge_about(google, calendar, mails):
    today = date(2027, 1, 8)
    def deadline(title, days, **fields):
        return deadline_item(mails(f"d-{title}"), title=title, due=(today + timedelta(days=days)).isoformat(), **fields)

    calendar.upsert(deadline("week", 7), "create")
    calendar.upsert(deadline("tomorrow", 1), "create")
    calendar.upsert(deadline("three", 3), "create")
    calendar.upsert(deadline("custom", 14, lead_days=14), "create")
    cancelled = calendar.upsert(deadline("cancelled", 7), "create")["ref"]
    calendar.upsert({"source": mails("c1")}, "mark_cancelled", cancelled)
    calendar.upsert({"kind": "reminder", "title": "Verzekering", "summary_ru": "Страховка", "due": "2027-02-07",
                     "lead_days": 30, "source": mails("r1")}, "create")  # entry date 2027-01-08
    calendar.upsert({"kind": "reminder", "title": "Later", "summary_ru": "Позже", "due": "2027-03-07",
                     "lead_days": 30, "source": mails("r2")}, "create")  # entry date 2027-02-05
    calendar.upsert(event_item(mails("e1"), start="2027-01-15T18:00:00+01:00"), "create")

    digest = calendar.digest_due(today.isoformat())
    reasons = {i["title"]: i["reason"] for i in digest["items"]}
    assert reasons == {
        "week": "due in 7 days",
        "tomorrow": "due tomorrow",
        "custom": "due in 14 days",
        "Verzekering": "reminder starts today",
    }
    assert calendar.digest_due("2027-06-01")["items"] == []


def test_shadow_mode_reads_but_never_writes(google, calendar, mails, settings):
    from dataclasses import replace

    calendar.settings = replace(settings, shadow_mode=True)
    result = calendar.upsert(event_item(mails("g1")), "create")
    assert result["status"] == "created" and result["shadow"] is True
    assert google.events == {}
    assert not any(method in ("POST", "PATCH", "DELETE") for method, _ in google.requests)


def test_unknown_source_and_action_are_rejected(calendar, mails):
    with pytest.raises(ItemError):
        calendar.upsert(event_item({"id": "unknown"}), "create")
    with pytest.raises(ItemError):
        calendar.upsert(event_item(mails("g1")), "delete")
    with pytest.raises(CalendarError):
        calendar.upsert({"source": mails("g2")}, "add_source", "nope")


def test_refs_are_short_and_unique(google, calendar, mails):
    refs = {calendar.upsert(event_item(mails(f"g{i}"), title=f"Activiteit {i}"), "create")["ref"] for i in range(30)}
    assert len(refs) == 30 and all(3 <= len(r) <= 8 for r in refs)


def test_find_filters_by_kind_and_range(google, calendar, mails):
    calendar.upsert(event_item(mails("g1")), "create")
    calendar.upsert(deadline_item(mails("g2")), "create")
    assert [r["kind"] for r in calendar.find("2026-12-01", "2027-01-31")] == ["event", "deadline"]
    assert [r["kind"] for r in calendar.find("2026-12-01", "2027-01-31", "deadline")] == ["deadline"]
    assert calendar.find("2027-02-01", "2027-02-28") == []
    with pytest.raises(CalendarError):
        calendar.find("2027-02-01", "2027-01-01")


def test_manual_entries_are_listed_but_have_no_ref(google, calendar):
    google.events["m"] = {"id": "m", "summary": "Tandarts", "start": {"date": "2027-01-05"}, "end": {"date": "2027-01-06"}}
    [row] = calendar.find("2027-01-01", "2027-01-31")
    assert row["kind"] == "manual" and row["ref"] is None and row["family_edited"] is False


def test_description_never_contains_the_email_body(google, calendar, mails):
    calendar.upsert(event_item(mails("g1")), "create")
    assert "Hello" not in only_event(google)["description"]
