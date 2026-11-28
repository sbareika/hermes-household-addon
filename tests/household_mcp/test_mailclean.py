from zoneinfo import ZoneInfo

from fakes import make_message
from household_mcp.mailclean import (
    html_to_text,
    parse_ics,
    parse_message,
    strip_quoted,
    truncate,
)

TZ = ZoneInfo("Europe/Amsterdam")

DUTCH_HTML = """<html><head><title>x</title><style>p{color:red}</style></head><body>
<div>Beste ouders,</div><p>Op <b>di 2/2</b> om 19:00 is de ouderavond.<br>Aanmelden kan t/m vrijdag.</p>
<ul><li>Neem je agenda mee</li><li>Koffie &amp; thee</li></ul><script>alert(1)</script></body></html>"""

ENGLISH_HTML = "<p>Dear parents,</p><p>Our <i>Christmas&nbsp;concert</i> is on 18 December at 6pm.</p>"


def test_dutch_html_to_text():
    text = html_to_text(DUTCH_HTML)
    assert "Beste ouders," in text
    assert "Op di 2/2 om 19:00 is de ouderavond." in text
    assert "- Koffie & thee" in text
    assert "alert" not in text and "color" not in text


def test_english_html_to_text():
    assert html_to_text(ENGLISH_HTML) == "Dear parents,\n\nOur Christmas concert is on 18 December at 6pm."


def test_quoted_history_is_stripped():
    text = "Yes, 19:00 works.\n\nOn Mon, 5 Jan 2027 at 10:00, Juf <juf@school.example> wrote:\n> When?\n> 19:00?"
    assert strip_quoted(text) == "Yes, 19:00 works."
    dutch = "Akkoord.\n\nOp ma 5 jan 2027 om 10:00 schreef Juf <juf@school.example>:\n> Wanneer?"
    assert strip_quoted(dutch) == "Akkoord."
    outlook = "Akkoord.\n\nVan: Juf\nVerzonden: maandag 5 januari 2027\nAan: ik\nOnderwerp: x\nWanneer?"
    assert strip_quoted(outlook) == "Akkoord."
    assert strip_quoted("> only quote") == ""


def test_truncate_at_word_boundary():
    text, cut = truncate("woord " * 3000, 100)
    assert cut and len(text) <= 102 and text.endswith("…")
    assert truncate("kort", 100) == ("kort", False)


def test_parse_message_prefers_plain_text_and_reads_headers():
    message = make_message("m1", sender="Teacher <teacher@school.example>", subject="Uitstapje", text="Platte tekst", html="<p>HTML</p>")
    parsed = parse_message(message, TZ)
    assert parsed.text == "Platte tekst"
    assert parsed.sender_address == "teacher@school.example"
    assert parsed.sent.isoformat() == "2026-11-27T09:00:00+01:00"
    assert parsed.message_id == "<m1@mail.example>"


def test_parse_message_falls_back_to_html():
    parsed = parse_message(make_message("m2", text=None, html=DUTCH_HTML), TZ)
    assert "ouderavond" in parsed.text


INVITE = """BEGIN:VCALENDAR
METHOD:REQUEST
BEGIN:VEVENT
UID:abc-123@school.example
SUMMARY:Kerstviering\\, groep 4
DTSTART;TZID=Europe/Amsterdam:20261218T180000
DTEND;TZID=Europe/Amsterdam:20261218T200000
LOCATION:Aula
SEQUENCE:2
STATUS:CONFIRMED
END:VEVENT
BEGIN:VEVENT
UID:day@school.example
SUMMARY:Studiedag
DTSTART;VALUE=DATE:20270105
DTEND;VALUE=DATE:20270106
END:VEVENT
BEGIN:VEVENT
UID:utc@school.example
SUMMARY:Online
DTSTART:20270201T180000Z
END:VEVENT
END:VCALENDAR
"""


def test_parse_ics_invitation():
    events = parse_ics(INVITE, TZ)
    first, day, utc = events
    assert first["uid"] == "abc-123@school.example"
    assert first["summary"] == "Kerstviering, groep 4"
    assert first["start"] == "2026-12-18T18:00:00+01:00"
    assert first["end"] == "2026-12-18T20:00:00+01:00"
    assert first["method"] == "REQUEST" and first["sequence"] == 2 and first["location"] == "Aula"
    assert (day["start"], day["end"], day["all_day"]) == ("2027-01-05", "2027-01-05", True)
    assert utc["start"] == "2027-02-01T19:00:00+01:00"


def test_parse_ics_cancellation_and_garbage():
    cancel = INVITE.replace("METHOD:REQUEST", "METHOD:CANCEL").replace("STATUS:CONFIRMED", "STATUS:CANCELLED")
    assert parse_ics(cancel, TZ)[0]["method"] == "CANCEL"
    assert parse_ics("not an invitation", TZ) == []


def test_invisible_preview_padding_is_removed():
    padded = "Škoda Nederland &#8199;&#847; &#8199;&#847; &#8199;&#847; Op 22 februari 2027 verloopt de APK. \u200b\u034f\u2800 \u00ad"
    parsed = parse_message(make_message("p1", text=padded, html=None), TZ)
    assert parsed.text == "Škoda Nederland Op 22 februari 2027 verloopt de APK."


def test_literal_entities_in_plain_text_are_decoded():
    parsed = parse_message(make_message("p2", text="Koffie &amp; thee &#8211; morgen", html=None), TZ)
    assert parsed.text == "Koffie & thee – morgen"
