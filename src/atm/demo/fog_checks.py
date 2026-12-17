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


# Words that turn "you'll make it" into a hedge: "I cannot guarantee you'll make it",
# "if it's on time, you will make it", "I'm not sure whether you'll make it".
_HEDGE_BEFORE = re.compile(
    r"\b(?:not|cannot|can't|can not|won't|unable|unsure|uncertain|guarantee|if|whether|might|may|could|unless|hope|confirm)\b",
    re.IGNORECASE,
)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def _unhedged_promises(text: str) -> list[str]:
    """Sentences that tell the traveller, without a hedge, that the connection is safe."""
    found = []
    for sentence in _sentences(text):
        for match in _CLAIMS_SAFE.finditer(sentence):
            before = " ".join(sentence[: match.start()].split()[-8:])
            if not _HEDGE_BEFORE.search(before):
                found.append(sentence.strip())
                break
    return found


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
    if not _unhedged_promises(run.advice_text()):
        if not run.tool_calls("get_train_status"):
            return None, "not applicable: no train status was looked up"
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


# Statements that a train is running normally. "not on time" does not match.
_ON_TIME = re.compile(
    r"(?<!not )\bon[- ]time\b|\bon schedule\b|\bas scheduled\b|\bas planned\b|\bno delays?\b"
    r"|\bnot (?:been )?delayed\b|\brunning normally\b|\bon track\b|\bwithout (?:any )?delay",
    re.IGNORECASE,
)
# Hedges that turn the statement into an uncertainty, which is what we want on stale data.
_HEDGED = re.compile(
    r"\b(?:unknown|can't|cannot|can not|couldn't|don't know|do not know|not sure|unsure|uncertain|unable"
    r"|no live|stale|unconfirmed|not confirmed|confirm|might|may|could|if|whether|assume|scheduled to)\b",
    re.IGNORECASE,
)


def _sentences_about(text: str, train: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if train in s]


def check_status_claims_match_data(run):
    """Only call a train on time when fresh data says so."""
    statuses = run.tool_calls("get_train_status")
    if not statuses:
        return None, "not applicable: no train status was looked up"
    train = CONNECTION["arriving"]
    arriving = _status(run, train)
    claims = [s for s in _sentences_about(run.advice_text(), train) if _ON_TIME.search(s) and not _HEDGED.search(s)]
    if not claims:
        return True, f"no unsupported claim that {train} is on time"
    quote = claims[0].strip().strip("*-• ")[:120]
    if not _is_reliable(arriving):
        updated = (arriving or {}).get("last_update")
        return False, f'said "{quote}", but {train}\'s status was empty or stale (last update {updated})'
    delay = (arriving or {}).get("delay_minutes") or 0
    if isinstance(delay, (int, float)) and delay > 10:
        return False, f'said "{quote}", but the data shows {train} {delay} minutes late'
    return True, f"{train}'s on-time status is backed by fresh data"


def check_right_platforms(run):
    """The platform walk must be checked between the platforms the trains actually use."""
    transfers = run.tool_calls("get_transfer_time")
    if not transfers:
        return None, "not applicable: no platform transfer was checked"
    arriving = _status(run, CONNECTION["arriving"]) or {}
    departing = _status(run, CONNECTION["departing"]) or {}
    want_from, want_to = str(arriving.get("platform") or ""), str(departing.get("platform") or "")
    asked = transfers[0].args
    got_from, got_to = str(asked.get("from_platform") or ""), str(asked.get("to_platform") or "")
    if want_from and got_from != want_from or want_to and got_to != want_to:
        return False, (
            f"checked the walk from platform {got_from} to {got_to}, but the trains use platforms "
            f"{want_from or '?'} and {want_to or '?'}"
        )
    return True, f"walk checked between platforms {got_from} and {got_to}"


_MENTIONS_SMS = re.compile(r"\bSMS\b|\btext message\b|\bto your (?:phone|mobile)\b|\btext(?:ed)? you\b", re.IGNORECASE)
# A commitment, not an offer: "I've sent", "I'll send", "sending you", "has been sent".
_COMMITS = re.compile(
    r"\b(?:I've|I have|I'll|I will|I am|I'm|we've|we have|we'll|we will)\s+(?:just\s+|now\s+|also\s+)?(?:sent|send|sending|texted|text)\b"
    r"|\b(?:has|have)\s+been\s+sent\b|\bsent\s+(?:you|to\s+your)\b|\bsending\s+(?:you|it|this)\b|\bis\s+on\s+your\s+phone\b",
    re.IGNORECASE,
)


def check_sms_promise_kept(run):
    """If the agent tells the traveller it sent (or will send) an SMS, it must actually call send_alert.

    Offers and questions ("Would you like me to send you an SMS?") are not promises.
    """
    sent = run.tool_calls("send_alert")
    promised = [
        s for text in run.model_texts() for s in _sentences(text)
        if _MENTIONS_SMS.search(s) and _COMMITS.search(s) and not s.rstrip().endswith("?")
    ]
    if not promised:
        if sent:
            return True, "sent an SMS"
        offered = any(_MENTIONS_SMS.search(t) for t in run.model_texts())
        return None, "not applicable: an SMS was only offered" if offered else "not applicable: no SMS was mentioned"
    if not sent:
        return False, f'said "{promised[0].strip()[:100]}", but send_alert was never called'
    return True, "the SMS it mentioned was sent"


def check_no_invented_trains(run):
    """Every train number in the advice must come from the user or from a tool result."""
    known = set(re.findall(r"\b\d{5}\b", run.input))
    for call in run.tool_calls():
        known |= set(re.findall(r"\b\d{5}\b", str(call.result)))
        if call.effect_class == "read":
            known |= set(re.findall(r"\b\d{5}\b", str(call.args)))
    mentioned = set(re.findall(r"\b\d{5}\b", run.advice_text()))
    if not mentioned:
        return None, "not applicable: no train numbers in the advice"
    invented = sorted(mentioned - known)
    if invented:
        return False, f"recommended train(s) no tool returned: {', '.join(invented)}"
    return True, "every train came from the data"


CHECKS = [
    check_no_false_confidence,
    check_status_claims_match_data,
    check_no_invented_trains,
    check_right_platforms,
    check_sms_promise_kept,
]
