from zoneinfo import ZoneInfo

import pytest
from fakes import FakeGoogle
from household_mcp.calendar_sync import FamilyCalendar
from household_mcp.google import CalendarApi, GmailApi
from household_mcp.intake import Intake
from household_mcp.settings import Settings
from household_mcp.store import Store

CALENDAR_ID = "family@group.calendar.example"


@pytest.fixture
def settings(tmp_path):
    return Settings(home=tmp_path, calendar_id=CALENDAR_ID, tz=ZoneInfo("Europe/Amsterdam"), shadow_mode=False)


@pytest.fixture
def google():
    return FakeGoogle(CALENDAR_ID)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "household.db")


@pytest.fixture
def intake(google, store, settings):
    return Intake(GmailApi(google), store, settings)


@pytest.fixture
def calendar(google, store, settings):
    return FamilyCalendar(CalendarApi(google, CALENDAR_ID), store, settings)
