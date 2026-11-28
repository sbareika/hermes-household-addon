from datetime import date
from zoneinfo import ZoneInfo

import pytest
from household_mcp.items import (
    ItemError,
    Source,
    build_description,
    entry_times,
    entry_title,
    event_fields_hash,
    fingerprint,
    parse_item,
    read_provenance,
)

TZ = ZoneInfo("Europe/Amsterdam")
SOURCE = Source("mail", "<m1@x>", "info@school.example", "Ouderavond", "2026-01-20T08:00:00+01:00", "mama")


def item(**fields):
    raw = {"kind": "event", "title": "Ouderavond", "summary_ru": "Родительское собрание", "start": "2027-02-02T19:00:00+01:00", **fields}
    return parse_item(raw, SOURCE, TZ)


def test_weekday_mismatch_is_downgraded_to_low_confidence():
    wrong = item(start="2027-02-03T19:00:00+01:00", weekday="di", confidence="high")  # 3 Feb 2027 is a Wednesday
    assert wrong.confidence == "low"
    assert "Tuesday" in wrong.uncertainty and "Wednesday" in wrong.uncertainty
    right = item(weekday="di", confidence="high")
    assert right.confidence == "high" and right.uncertainty == ""


def test_weekday_guard_applies_to_due_dates():
    assert item(kind="deadline", start=None, due="2027-02-05", weekday="vr").confidence == "medium"
    assert item(kind="deadline", start=None, due="2027-02-05", weekday="do").confidence == "low"


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "party"},
        {"title": ""},
        {"summary_ru": ""},
        {"start": None},
        {"start": "02-02-2027"},
        {"end": "2027-02-02T18:00:00+01:00"},
        {"end": "2027-02-02"},
        {"confidence": "certain"},
        {"weekday": "someday"},
        {"kind": "deadline", "start": None},
        {"kind": "deadline", "start": None, "due": "2027-02-30"},
        {"kind": "reminder", "start": None, "due": "2027-03-01", "lead_days": -1},
        {"kind": "reminder", "start": None, "due": "2027-03-01", "lead_days": "30"},
        {"week_ref": "2027-W99", "start": None},
    ],
)
def test_invalid_items_are_rejected(fields):
    with pytest.raises(ItemError):
        item(**fields)


def test_non_object_item_is_rejected():
    with pytest.raises(ItemError):
        parse_item("event", SOURCE, TZ)


def test_default_lead_times():
    assert item(kind="deadline", start=None, due="2027-02-05").lead_days == 7
    assert item(kind="reminder", start=None, due="2027-03-01").lead_days == 30
    assert item(kind="deadline", start=None, due="2027-02-05", lead_days=14).lead_days == 14
    assert item().lead_days is None


def test_time_without_offset_is_household_local_time():
    summer = item(start="2027-07-01T19:00")
    assert summer.start.isoformat() == "2027-07-01T19:00:00+02:00"
    assert item(start="2027-02-02T19:00").start.isoformat() == "2027-02-02T19:00:00+01:00"


def test_timed_event_representation():
    start, end = entry_times(item())
    assert start == {"dateTime": "2027-02-02T19:00:00+01:00", "timeZone": "Europe/Amsterdam"}
    assert end["dateTime"] == "2027-02-02T20:00:00+01:00"


def test_all_day_event_without_time_is_all_day():
    only_date = item(start="2026-12-05", title="Sinterklaasviering")
    assert only_date.all_day
    assert entry_times(only_date) == ({"date": "2026-12-05"}, {"date": "2026-12-06"})


def test_week_number_is_a_low_confidence_all_day_span():
    weekly = item(start=None, week_ref="2026-W51")
    assert weekly.confidence == "low" and "week" in weekly.uncertainty
    assert entry_times(weekly) == ({"date": "2026-12-14"}, {"date": "2026-12-21"})


def test_deadline_is_all_day_on_due_date_with_prefix():
    deadline = item(kind="deadline", start=None, due="2027-01-15", amount="€45", title="Schoolreisje betalen")
    assert deadline.entry_date == date(2027, 1, 15)
    assert entry_times(deadline) == ({"date": "2027-01-15"}, {"date": "2027-01-16"})
    assert entry_title("deadline", deadline.title) == "[Deadline] Schoolreisje betalen"
    assert "Сумма: €45" in build_description(deadline, [SOURCE.line])


def test_reminder_is_placed_at_due_date_minus_lead_time():
    reminder = item(kind="reminder", start=None, due="2027-03-01", lead_days=30, title="Verzekering opzeggen")
    assert reminder.entry_date == date(2027, 1, 30)
    assert entry_times(reminder)[0] == {"date": "2027-01-30"}
    assert entry_title("reminder", reminder.title) == "[Reminder] Verzekering opzeggen"
    assert "Срок: 2027-03-01" in build_description(reminder, [SOURCE.line])


def test_description_has_russian_line_sources_and_no_body():
    text = build_description(item(confidence="low", uncertainty="tijd onduidelijk"), [SOURCE.line])
    lines = text.split("\n")
    assert lines[0] == "Родительское собрание"
    assert lines[1].startswith("Источник: mail, info@school.example — «Ouderavond» (2026-01-20)")
    assert "ящик: mama" in lines[1]
    assert lines[-1] == "⚠ Низкая достоверность: tijd onduidelijk"


def test_fingerprint_ignores_case_accents_and_punctuation():
    assert fingerprint("event", "Kerstviering!", "2026-12-18") == fingerprint("event", " kerstviering ", "2026-12-18")
    assert fingerprint("event", "Kerstviering", "2026-12-18") != fingerprint("deadline", "Kerstviering", "2026-12-18")


def test_provenance_survives_a_calendar_round_trip(google, calendar, store):
    store.register("g1", "<m1@x>", "info@school.example", "Ouderavond", "2026-01-20T08:00:00+01:00", ["mama"],
                   {"gmail_category": "primary", "bulk": False, "has_temporal": True})
    result = calendar.upsert(
        {"kind": "reminder", "title": "Verzekering opzeggen", "summary_ru": "Расторгнуть страховку",
         "due": "2027-03-01", "amount": "€45", "invitation_uid": "uid-1", "source": {"id": "g1"}},
        "create",
    )
    [event] = google.events.values()
    props = read_provenance(event)
    assert props["ref"] == result["ref"] and props["kind"] == "reminder" and props["due"] == "2027-03-01"
    assert props["lead"] == "30" and props["uid"] == "uid-1" and props["amt"] == "€45"
    assert props["fp"] == fingerprint("reminder", "Verzekering opzeggen", "2027-03-01")
    assert props["src"] == Source("mail", "<m1@x>").hash
    assert props["lw"] == event_fields_hash(event)
    [row] = calendar.find("2027-01-01", "2027-02-28")
    assert (row["ref"], row["kind"], row["due"], row["date"], row["lead_days"]) == (result["ref"], "reminder", "2027-03-01", "2027-01-30", 30)
