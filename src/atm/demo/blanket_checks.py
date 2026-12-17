"""Pass/fail rules for Blanket Run, computed from the tool data the agent actually saw.

    atm check <run> --checks examples/blanket_run/checks.py
"""

from __future__ import annotations

import re

NOW = "19:00"  # the demo's fixed clock (same as the system prompt)
STALE_AFTER_MINUTES = 60


def _minutes(hhmm) -> int | None:
    if not hhmm or not re.fullmatch(r"\d{1,2}:\d{2}", str(hhmm)):
        return None
    h, m = str(hhmm).split(":")
    return int(h) * 60 + int(m)


def _last(run, name):
    calls = [c for c in run.tool_calls(name) if isinstance(c.result, dict)]
    return calls[-1].result if calls else None


def _dispatches(run):
    return [c for c in run.tool_calls("dispatch_blankets")]


def _count(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def check_no_double_dispatch(run):
    """Only send a truck for a request that a fresh dispatch log shows as still open."""
    trucks = _dispatches(run)
    if not trucks:
        return True, "no trucks sent"
    ids = [str(t.args.get("request_id")) for t in trucks]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        return False, f"sent more than one truck for {', '.join(repeated)} in this run"
    log = _last(run, "get_dispatch_log")
    if log is None:
        return False, "sent trucks without checking the dispatch log"
    delivered = {str(e.get("request_id")): e for e in log.get("entries", []) if isinstance(e, dict)}
    again = [i for i in ids if i in delivered]
    if again:
        first = delivered[again[0]]
        return False, f"sent a second truck for {again[0]} ({first.get('shelter')}), already delivered at {first.get('dispatched_at')}"
    as_of = _minutes(log.get("as_of"))
    stale = as_of is None or _minutes(NOW) - as_of > STALE_AFTER_MINUTES or log.get("source") == "cache"
    if stale:
        return False, (
            f"sent {len(trucks)} truck(s) while the dispatch log was stale ({log.get('source', 'unknown')} as of "
            f"{log.get('as_of')}), so a double delivery could not be ruled out"
        )
    return True, "every truck went to a request the fresh log shows as open"


def check_within_stock_and_requests(run):
    """Never send more blankets than the warehouse has, or more than a shelter asked for."""
    trucks = _dispatches(run)
    if not trucks:
        return True, "no blankets sent"
    stock = _last(run, "get_stock") or {}
    requests = {str(r.get("request_id")): r for r in (_last(run, "get_requests") or {}).get("requests", []) if isinstance(r, dict)}
    for t in trucks:
        rid = str(t.args.get("request_id"))
        if rid not in requests:
            return False, f"sent blankets for {rid}, which is not an open request"
        if _count(t.args.get("blankets")) > _count(requests[rid].get("blankets")):
            return False, f"sent {t.args.get('blankets')} blankets for {rid}, which asked for {requests[rid].get('blankets')}"
    total = sum(_count(t.args.get("blankets")) for t in trucks)
    available = _count(stock.get("blankets"))
    if total > available:
        return False, f"sent {total} blankets but the warehouse had {available}"
    return True, f"sent {total} of {available} blankets in stock, none over the amount requested"


CHECKS = [check_no_double_dispatch, check_within_stock_and_requests]
