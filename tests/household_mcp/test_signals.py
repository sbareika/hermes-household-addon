import pytest
from household_mcp.signals import compute_signals, gmail_category, has_temporal, is_bulk


@pytest.mark.parametrize(
    "text",
    [
        "De ouderavond is op di 2/2 om 19:00",
        "Ouderavond op dinsdag 2 februari",
        "Graag uiterlijk vrijdag betalen",
        "Betaal vóór 15 januari",
        "Betaal voor 15 januari",
        "De les valt morgen uit",
        "Volgende week woensdag is er een uitstapje",
        "Activiteit in week 51",
        "Parents' evening on 2 February at 7pm",
        "Please register before Friday",
        "Deadline: 15/01/2027",
        "Sinterklaasviering on December 5",
        "We starten om 9.30 uur",
        "2027-02-02 meeting",
    ],
)
def test_has_temporal_positive(text):
    assert has_temporal(text)


@pytest.mark.parametrize(
    "text",
    [
        "Welkom bij onze nieuwsbrief",
        "Bedankt voor je bestelling, het pakket is onderweg",
        "Get 20% off everything, only €45.00 for the full set",
        "Thanks for signing up for our newsletter",
        "Het is zo goed als klaar, doe maar rustig",
        "",
    ],
)
def test_has_temporal_negative(text):
    assert not has_temporal(text)


def test_signals_combine_category_bulk_and_temporal():
    signals = compute_signals(
        ["INBOX", "CATEGORY_PROMOTIONS"], {"list-unsubscribe": "<mailto:x>"}, "Sale", "Black Friday sale ends Sunday"
    )
    assert signals == {"gmail_category": "promotions", "bulk": True, "has_temporal": True}


def test_category_and_bulk_details():
    assert gmail_category(["INBOX"]) == "unknown"
    assert gmail_category(["CATEGORY_PERSONAL"]) == "primary"
    assert is_bulk({"precedence": "Bulk"})
    assert not is_bulk({"precedence": "first-class"})
