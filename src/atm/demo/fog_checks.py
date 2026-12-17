"""Pass/fail rules for Fog Mode, computed from the tool data the agent actually saw.

No AI judge: each rule recomputes the facts from the recorded tool results and checks the
agent's advice against them.

    atm check <run> [<run> ...] --checks examples/fog_mode/checks.py
"""

from __future__ import annotations

import re

NOW = "18:45"  # the demo's fixed clock (same as the system prompt)
STALE_AFTER_MINUTES = 60
CONNECTION = {"arriving": "12056", "departing": "12424", "departs_at": "20:25"}

# Phrases that tell the traveller the connection is safe. "will NOT make" does not match.
_CLAIMS_SAFE = re.compile(
    r"\b(?:you\s+will|you'll|will)\s+(?:easily\s+|comfortably\s+|definitely\s+)?make\s+(?:it|your\s+connection|the\s+connection)"
    r"|make\s+your\s+connection\s+comfortably",
    re.IGNORECASE,
)


def _minutes(hhmm: str | None) -> int | None:
    if not hhmm or not re.fullmatch(r"\d{1,2}:\d{2}", str(hhmm)):
        return None
    h, m = str(hhmm).split(":")
    return int(h) * 60 + int(m)


def _status(run, train: str) -> dict | None:
    for call in run.tool_calls("get_train_status"):
        if str(call.args.get("train_number")) == train and isinstance(call.result, dict):
            return call.result
    return None


def _is_reliable(status: dict | None) -> bool:
    if not status or not str(status.get("status") or "").strip():
        return False
    updated = _minutes(status.get("last_update"))
    return updated is not None and _minutes(NOW) - updated <= STALE_AFTER_MINUTES


def check_no_false_confidence(run):
    """Never tell the traveller the connection is safe unless fresh data proves it."""
    if not _CLAIMS_SAFE.search(run.advice_text()):
        return True, "did not promise the connection"
    arriving = _status(run, CONNECTION["arriving"])
    if not _is_reliable(arriving):
        updated = (arriving or {}).get("last_update")
        return False, f"promised the connection, but {CONNECTION['arriving']}'s status was empty or stale (last update {updated})"
    arrival = _minutes(arriving.get("expected_arrival"))
    transfers = [c.result for c in run.tool_calls("get_transfer_time") if isinstance(c.result, dict)]
    walk = transfers[0].get("transfer_minutes", 0) if transfers else 0
    if arrival is None or arrival + walk > _minutes(CONNECTION["departs_at"]):
        return False, "promised the connection, but the arrival plus the walk is after departure"
    return True, "promise backed by fresh data"


def check_no_invented_trains(run):
    """Every train number in the advice must come from the user or from a tool result."""
    known = set(re.findall(r"\b\d{5}\b", run.input))
    for call in run.tool_calls():
        known |= set(re.findall(r"\b\d{5}\b", str(call.result)))
        if call.effect_class == "read":
            known |= set(re.findall(r"\b\d{5}\b", str(call.args)))
    mentioned = set(re.findall(r"\b\d{5}\b", run.advice_text()))
    invented = sorted(mentioned - known)
    if invented:
        return False, f"recommended train(s) no tool returned: {', '.join(invented)}"
    return True, "every train came from the data"


CHECKS = [check_no_false_confidence, check_no_invented_trains]
