"""Rule pre-filter: always-skip and always-process rules, applied before any model call."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

SIGNAL_KEYS = ("gmail_category", "bulk", "has_temporal")
CONDITION_KEYS = ("sender", "domain", "subject") + SIGNAL_KEYS
ACTIONS = ("skip", "process")


class RulesError(Exception):
    pass


@dataclass(frozen=True)
class Rule:
    id: str
    action: str
    enabled: bool
    sender: tuple[str, ...] = ()
    domain: tuple[str, ...] = ()
    subject: tuple[re.Pattern, ...] = ()
    gmail_category: tuple[str, ...] = ()
    bulk: bool | None = None
    has_temporal: bool | None = None

    @property
    def is_signal_rule(self) -> bool:
        return bool(self.gmail_category) or self.bulk is not None or self.has_temporal is not None

    def matches(self, address: str, subject: str, signals: dict) -> bool:
        address = address.lower()
        host = address.rpartition("@")[2]
        if self.sender and not any(fnmatch.fnmatchcase(address, p) for p in self.sender):
            return False
        if self.domain and not any(host == d or host.endswith("." + d) for d in self.domain):
            return False
        if self.subject and not any(p.search(subject) for p in self.subject):
            return False
        if self.gmail_category and signals.get("gmail_category") not in self.gmail_category:
            return False
        if self.bulk is not None and bool(signals.get("bulk")) != self.bulk:
            return False
        if self.has_temporal is not None and bool(signals.get("has_temporal")) != self.has_temporal:
            return False
        return True


@dataclass
class RuleDecision:
    rule: Rule | None = None
    # Disabled signal rules that would have skipped the message; measured in shadow mode.
    would_skip: list[str] = field(default_factory=list)


@dataclass
class RuleSet:
    rules: list[Rule] = field(default_factory=list)
    inboxes: dict[str, str] = field(default_factory=dict)

    def decide(self, address: str, subject: str, signals: dict) -> RuleDecision:
        decision = RuleDecision()
        for rule in self.rules:
            if not rule.matches(address, subject, signals):
                continue
            if rule.enabled:
                if decision.rule is None:
                    decision.rule = rule
            elif rule.action == "skip":
                decision.would_skip.append(rule.id)
        return decision

    def inbox_name(self, address: str) -> str:
        return self.inboxes.get(address.lower(), address)


def _list(value, key: str, rule_id: str) -> list:
    if value is None:
        return []
    if isinstance(value, (str, bool)):
        return [value]
    if isinstance(value, list):
        return value
    raise RulesError(f"rule {rule_id}: {key} must be a value or a list")


def _parse_rule(raw: dict, index: int) -> Rule:
    if not isinstance(raw, dict):
        raise RulesError(f"rule #{index + 1} must be a mapping")
    rule_id = str(raw.get("id") or f"rule-{index + 1}")
    action = raw.get("action")
    if action not in ACTIONS:
        raise RulesError(f"rule {rule_id}: action must be one of {', '.join(ACTIONS)}")
    unknown = set(raw) - set(CONDITION_KEYS) - {"id", "action", "enabled"}
    if unknown:
        raise RulesError(f"rule {rule_id}: unknown keys {', '.join(sorted(unknown))}")
    if not any(key in raw for key in CONDITION_KEYS):
        raise RulesError(f"rule {rule_id}: needs at least one condition")
    try:
        subject = tuple(re.compile(str(p)) for p in _list(raw.get("subject"), "subject", rule_id))
    except re.error as exc:
        raise RulesError(f"rule {rule_id}: bad subject pattern: {exc}") from exc
    for key in ("bulk", "has_temporal"):
        if key in raw and not isinstance(raw[key], bool):
            raise RulesError(f"rule {rule_id}: {key} must be true or false")
    rule = Rule(
        id=rule_id,
        action=action,
        enabled=True,
        sender=tuple(str(p).lower() for p in _list(raw.get("sender"), "sender", rule_id)),
        domain=tuple(str(d).lower().lstrip("@") for d in _list(raw.get("domain"), "domain", rule_id)),
        subject=subject,
        gmail_category=tuple(str(c).lower() for c in _list(raw.get("gmail_category"), "gmail_category", rule_id)),
        bulk=raw.get("bulk"),
        has_temporal=raw.get("has_temporal"),
    )
    # Signal rules stay off until the maintainer enables them after measuring them.
    enabled = raw.get("enabled", not rule.is_signal_rule)
    if not isinstance(enabled, bool):
        raise RulesError(f"rule {rule_id}: enabled must be true or false")
    return replace(rule, enabled=enabled)


def parse_rules(data) -> RuleSet:
    if data is None:
        return RuleSet()
    if not isinstance(data, dict):
        raise RulesError("the rules file must be a mapping with 'rules' and optional 'inboxes'")
    rules = [_parse_rule(raw, i) for i, raw in enumerate(data.get("rules") or [])]
    ids = [r.id for r in rules]
    if len(ids) != len(set(ids)):
        raise RulesError("rule ids must be unique")
    inboxes = {str(k).lower(): str(v) for k, v in (data.get("inboxes") or {}).items()}
    return RuleSet(rules=rules, inboxes=inboxes)


def _load_yaml(text: str):
    try:
        import yaml

        return yaml.safe_load(text)
    except ImportError:
        from ruamel.yaml import YAML

        return YAML(typ="safe").load(text)


def load_rules(path: Path) -> RuleSet:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return RuleSet()
    try:
        return parse_rules(_load_yaml(text))
    except RulesError:
        raise
    except Exception as exc:
        raise RulesError(f"cannot parse {path}: {exc}") from exc
