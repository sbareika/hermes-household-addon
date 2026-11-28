"""Round trip against the real Family calendar. Skipped unless HOUSEHOLD_IT_DIR points at a folder
with google-token.json and calendar_id.txt (kept outside the repository). It creates one entry far in
the future and removes it again."""

import os
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from household_mcp.calendar_sync import FamilyCalendar
from household_mcp.google import CalendarApi, GoogleHttp, TokenSource
from household_mcp.items import read_provenance
from household_mcp.settings import Settings
from household_mcp.store import Store

folder = os.environ.get("HOUSEHOLD_IT_DIR")
pytestmark = pytest.mark.skipif(not folder, reason="HOUSEHOLD_IT_DIR is not set")

SIGNALS = {"gmail_category": "primary", "bulk": False, "has_temporal": True}
TITLE = "Integratietest (wordt verwijderd)"


def item(start):
    return {"kind": "event", "title": TITLE, "summary_ru": "Интеграционный тест", "start": start, "source": {"id": "it1"}}


def test_provenance_round_trip_and_update(tmp_path):
    home = Path(folder).expanduser()
    calendar_id = (home / "calendar_id.txt").read_text().strip()
    settings = Settings(home=tmp_path, calendar_id=calendar_id, tz=ZoneInfo("Europe/Amsterdam"), shadow_mode=False)
    api = CalendarApi(GoogleHttp(calendar_id, TokenSource(home / "google-token.json")), calendar_id)
    store = Store(tmp_path / "db.sqlite")
    store.register("it1", "<it1@example.test>", "sender@example.test", "Integration test",
                   "2026-11-28T12:00:00+01:00", ["inbox"], SIGNALS)
    calendar = FamilyCalendar(api, store, settings)
    ref = None
    try:
        ref = calendar.upsert(item("2031-03-02T19:00:00+01:00"), "create")["ref"]
        [row] = [r for r in calendar.find("2031-03-02", "2031-03-02") if r["ref"] == ref]
        assert row["kind"] == "event" and row["family_edited"] is False
        [event] = api.list(private=[f"ref={ref}"])
        assert read_provenance(event)["fp"] and event["start"]["dateTime"].startswith("2031-03-02T19:00:00")
        assert calendar.upsert(item("2031-03-02T20:00:00+01:00"), "update", ref)["status"] == "updated"
        assert api.list(private=[f"ref={ref}"])[0]["start"]["dateTime"].startswith("2031-03-02T20:00:00")
        assert calendar.upsert(item("2031-03-02T20:00:00+01:00"), "create")["status"] == "duplicate"
    finally:
        for event in api.list(private=[f"ref={ref}"] if ref else ["v=1"]):
            api.delete(event["id"])
    assert api.list(private=[f"ref={ref}"]) == []
