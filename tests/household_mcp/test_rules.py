from pathlib import Path

import pytest
from household_mcp.rules import RulesError, load_rules, parse_rules

SIGNALS = {"gmail_category": "promotions", "bulk": True, "has_temporal": False}


def test_missing_rules_file_means_no_rules(tmp_path):
    rules = load_rules(tmp_path / "rules.yaml")
    assert rules.rules == []
    assert rules.decide("a@b.example", "Hi", SIGNALS).rule is None


def test_skip_by_domain_and_sender():
    rules = parse_rules({"rules": [
        {"id": "shop", "action": "skip", "domain": "shop.example"},
        {"id": "bank", "action": "skip", "sender": ["noreply@bank.*"]},
    ]})
    assert rules.decide("deals@mail.shop.example", "x", SIGNALS).rule.id == "shop"
    assert rules.decide("NoReply@bank.example", "x", SIGNALS).rule.id == "bank"
    assert rules.decide("juf@school.example", "x", SIGNALS).rule is None


def test_trusted_sender_goes_to_extraction():
    rules = parse_rules({"rules": [{"id": "school", "action": "process", "sender": "*@school.example"}]})
    decision = rules.decide("info@school.example", "Nieuwsbrief", SIGNALS)
    assert decision.rule.action == "process"


def test_subject_pattern():
    rules = parse_rules({"rules": [{"id": "bf", "action": "skip", "subject": "(?i)black friday"}]})
    assert rules.decide("a@b.example", "BLACK FRIDAY deals", SIGNALS).rule.id == "bf"
    assert rules.decide("a@b.example", "Ouderavond", SIGNALS).rule is None


def test_signal_rules_are_off_until_enabled():
    raw = {"id": "promo", "action": "skip", "gmail_category": "promotions", "has_temporal": False}
    off = parse_rules({"rules": [raw]}).decide("a@b.example", "x", SIGNALS)
    assert off.rule is None
    assert off.would_skip == ["promo"]
    on = parse_rules({"rules": [{**raw, "enabled": True}]}).decide("a@b.example", "x", SIGNALS)
    assert on.rule.id == "promo"
    with_date = parse_rules({"rules": [{**raw, "enabled": True}]}).decide(
        "a@b.example", "x", {**SIGNALS, "has_temporal": True}
    )
    assert with_date.rule is None


def test_loads_yaml_file(tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_text(
        "inboxes:\n  Parent@Gmail.example: mama\nrules:\n  - id: spam\n    action: skip\n    domain: spam.example\n",
        encoding="utf-8",
    )
    rules = load_rules(path)
    assert rules.inbox_name("parent@gmail.example") == "mama"
    assert rules.rules[0].id == "spam"


def test_example_rules_file_is_valid_and_ships_no_active_signal_rule():
    path = Path(__file__).parents[2] / "hermes_household/agent/mcp/household/rules.example.yaml"
    rules = load_rules(path)
    assert [r.id for r in rules.rules] == ["webshop-noise", "school", "promo-without-dates"]
    assert not any(r.enabled for r in rules.rules if r.is_signal_rule)


@pytest.mark.parametrize(
    "data",
    [
        {"rules": [{"id": "x", "action": "delete", "domain": "a.example"}]},
        {"rules": [{"id": "x", "action": "skip"}]},
        {"rules": [{"id": "x", "action": "skip", "domian": "a.example"}]},
        {"rules": [{"id": "x", "action": "skip", "subject": "("}]},
        {"rules": [{"id": "x", "action": "skip", "domain": "a"}, {"id": "x", "action": "skip", "domain": "b"}]},
    ],
)
def test_invalid_rules_are_rejected(data):
    with pytest.raises(RulesError):
        parse_rules(data)
