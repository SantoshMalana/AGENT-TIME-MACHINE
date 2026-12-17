"""Scrub secrets and personal data before anything is written to disk or sent to AWS.

Each sensitive value becomes a stable placeholder for the whole run (the same email is always
``<email_1>``), so the agent's story still reads correctly and replay still matches:

* record: real request -> scrub -> hash -> store
* replay: request already holds placeholders from the recording -> scrub is a no-op -> same hash

Only string values are scrubbed. Keys that replay depends on (``toolUseId``) and binary model
signatures are never touched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

SKIP_KEYS = frozenset({"toolUseId", "signature", "redactedContent"})


def _luhn_ok(digits: str) -> bool:
    total, double = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if double:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        double = not double
    return total % 10 == 0


@dataclass
class Rule:
    name: str
    pattern: re.Pattern[str]
    accept: Callable[[str], bool] = lambda value: True


RULES: list[Rule] = [
    Rule("aws_key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    Rule("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    Rule("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{16,}=*")),
    Rule("api_key", re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{20,}\b")),
    Rule("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    Rule(
        "card",
        re.compile(r"\b(?:\d[ -]?){12,18}\d\b"),
        lambda v: 13 <= len(re.sub(r"\D", "", v)) <= 19 and _luhn_ok(re.sub(r"\D", "", v)),
    ),
    # Exactly 12 digits: not part of a longer number such as a 16-digit card that failed Luhn.
    Rule("aadhaar", re.compile(r"(?<!\d)(?<!\d[ -])[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?![ -]?\d)")),
    Rule("pan", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    Rule("phone", re.compile(r"(?<![\w<])(?<!\d[ -])(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?![ -]?\d)")),
]

_PLACEHOLDER = re.compile(r"<[a-z_]+_\d+>")


@dataclass
class Scrubber:
    """Stateful per run: the same value always maps to the same placeholder."""

    rules: list[Rule] = field(default_factory=lambda: list(RULES))
    mapping: dict[tuple[str, str], str] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)

    def _placeholder(self, rule: str, value: str) -> str:
        key = (rule, value)
        if key not in self.mapping:
            self.counts[rule] = self.counts.get(rule, 0) + 1
            self.mapping[key] = f"<{rule}_{self.counts[rule]}>"
        return self.mapping[key]

    def scrub_text(self, text: str) -> str:
        for rule in self.rules:

            def replace(match: re.Match[str], rule: Rule = rule) -> str:
                value = match.group(0)
                if _PLACEHOLDER.fullmatch(value) or not rule.accept(value):
                    return value
                return self._placeholder(rule.name, value)

            text = rule.pattern.sub(replace, text)
        return text

    def scrub(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.scrub_text(obj)
        if isinstance(obj, dict):
            return {k: (v if k in SKIP_KEYS else self.scrub(v)) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.scrub(v) for v in obj]
        return obj

    def summary(self) -> dict[str, int]:
        """How many distinct values of each kind were hidden in this run."""
        return dict(self.counts)
