import pytest
from fakes import FakeGoogle
from household_mcp.google import CalendarApi, ForbiddenRequest, GmailApi, check_request

CAL = "family@group.calendar.example"
OTHER = "someone@gmail.example"


def test_calendar_writes_to_any_other_calendar_are_rejected():
    google = FakeGoogle(CAL)
    wrong = CalendarApi(google, OTHER)
    with pytest.raises(ForbiddenRequest):
        wrong.insert({"summary": "x"})
    with pytest.raises(ForbiddenRequest):
        wrong.delete("ev1")
    with pytest.raises(ForbiddenRequest):
        wrong.patch("ev1", {})
    assert google.events == {}


def test_primary_calendar_is_not_reachable():
    for method in ("POST", "GET", "DELETE"):
        with pytest.raises(ForbiddenRequest):
            check_request(method, "/calendar/v3/calendars/primary/events", CAL)
    with pytest.raises(ForbiddenRequest):
        check_request("GET", "/calendar/v3/users/me/calendarList", CAL)


def test_configured_calendar_is_allowed():
    check_request("POST", f"/calendar/v3/calendars/{CAL}/events", CAL)
    check_request("PATCH", f"/calendar/v3/calendars/{CAL}/events/abc", CAL)
    check_request("DELETE", f"/calendar/v3/calendars/{CAL}/events/abc", CAL)


def test_no_calendar_calendar_id_means_no_calendar_access():
    with pytest.raises(ForbiddenRequest):
        check_request("GET", "/calendar/v3/calendars//events", "")


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/gmail/v1/users/me/messages/send"),
        ("POST", "/gmail/v1/users/me/drafts"),
        ("POST", "/gmail/v1/users/me/drafts/send"),
        ("POST", "/gmail/v1/users/me/messages/import"),
        ("POST", "/gmail/v1/users/me/messages/insert"),
        ("DELETE", "/gmail/v1/users/me/messages/abc"),
        ("POST", "/gmail/v1/users/me/messages/abc/delete"),
        ("PUT", "/gmail/v1/users/me/settings/forwardingAddresses"),
        ("GET", "/drive/v3/files"),
        ("POST", f"/calendar/v3/calendars/{CAL}/events/abc/move"),
    ],
)
def test_nothing_can_send_mail_or_leave_the_scope(method, path):
    with pytest.raises(ForbiddenRequest):
        check_request(method, path, CAL)


def test_gmail_wrapper_only_uses_allowed_routes(google):
    api = GmailApi(google)
    api.ensure_label("household/processed")
    api.list_ids(["INBOX"])
    assert all(m in ("GET", "POST") for m, _ in google.requests)
