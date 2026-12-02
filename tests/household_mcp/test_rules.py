from dataclasses import replace
from pathlib import Path

import pytest
from household_mcp.rules import RuleSet, RulesError, load_rules, parse_rules

NOTIFICATION = "no-reply@" + "mail.parro.com"  # a subdomain of the vendor domain, built so no address is in the file


def test_missing_rules_file_means_no_rules(tmp_path):
    rules = load_rules(tmp_path / "rules.yaml")
    assert rules.rules == []
    assert rules.decide("a@b.example", "Hi") is None


def test_skip_by_domain_and_sender():
    rules = parse_rules({"rules": [
        {"id": "shop", "action": "skip", "domain": "shop.example"},
        {"id": "bank", "action": "skip", "sender": ["noreply@bank.*"]},
    ]})
    assert rules.decide("deals@mail.shop.example", "x").id == "shop"
    assert rules.decide("NoReply@bank.example", "x").id == "bank"
    assert rules.decide("juf@school.example", "x") is None


def test_trusted_sender_goes_to_extraction():
    rules = parse_rules({"rules": [{"id": "school", "action": "process", "sender": "*@school.example"}]})
    decision = rules.decide("info@school.example", "Nieuwsbrief")
    assert decision.action == "process"


def test_subject_pattern():
    rules = parse_rules({"rules": [{"id": "bf", "action": "skip", "subject": "(?i)black friday"}]})
    assert rules.decide("a@b.example", "BLACK FRIDAY deals").id == "bf"
    assert rules.decide("a@b.example", "Ouderavond") is None


def test_disabled_rule_is_ignored():
    rules = parse_rules({"rules": [{"id": "shop", "action": "skip", "domain": "shop.example", "enabled": False}]})
    assert rules.decide("deals@shop.example", "x") is None


def test_removed_signal_condition_is_rejected_by_name():
    with pytest.raises(RulesError, match="unknown keys bulk"):
        parse_rules({"rules": [{"id": "promo", "action": "skip", "domain": "shop.example", "bulk": True}]})


def test_loads_yaml_file(tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_text(
        "inboxes:\n  Parent@Gmail.example: mama\nrules:\n  - id: spam\n    action: skip\n    domain: spam.example\n",
        encoding="utf-8",
    )
    rules = load_rules(path)
    assert rules.inbox_name("parent@gmail.example") == "mama"
    assert rules.rules[0].id == "spam"


def test_example_rules_file_is_valid():
    path = Path(__file__).parents[2] / "hermes_household/agent/mcp/household/rules.example.yaml"
    rules = load_rules(path)
    assert [r.id for r in rules.rules] == ["webshop-noise", "school", "parro-notifications"]


def test_the_parro_rule_in_the_example_is_off_until_enabled():
    path = Path(__file__).parents[2] / "hermes_household/agent/mcp/household/rules.example.yaml"
    rules = load_rules(path)
    parro = rules.rules[2]
    assert not parro.enabled
    assert rules.decide(NOTIFICATION, "Nieuw bericht") is None
    parro = replace(parro, enabled=True)
    assert RuleSet([parro]).decide(NOTIFICATION, "Nieuw bericht").id == "parro-notifications"
    assert RuleSet([parro]).decide("juf@school.example", "Nieuw bericht") is None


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
