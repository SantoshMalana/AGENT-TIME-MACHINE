"""Automatic root cause by experiment ("ablation"), not by asking an AI to guess.

For a run that fails its checks, take each tool result the agent relied on (read-only tools),
earliest first. Fork the run at that step with the result replaced by "data unavailable", let
the agent continue live, and re-run the checks. If taking that one result away turns FAIL into
PASS, the failure depended on it. The earliest such step is the root cause.

Live model calls vary, so each step can be tried several times:

* every try flips      -> "confirmed"
* more than half flip  -> "probable"
* otherwise            -> "no effect"

Research context: automatic step attribution is unsolved (the best method on the Who&When
benchmark finds the failing step about 14% of the time). A verified re-run is evidence,
not a guess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .checks import run_checks, verdict
from .store import RunStore, now_iso

# What the agent sees instead of the tool's data. Neutral wording: it must not hint at the test.
ABLATED_RESULT: dict[str, Any] = {
    "status": "error",
    "content": [{"text": "Tool error: no reliable data is available for this request right now."}],
}

ForkRunner = Callable[[int, dict[str, Any]], dict[str, Any]]
"""Runs a fork of the source run at step N with the given tool result; returns the fork run."""


@dataclass
class Candidate:
    step: int
    tool: str
    trials: list[dict[str, Any]] = field(default_factory=list)  # {"runId", "passed"}

    @property
    def flips(self) -> int:
        return sum(1 for t in self.trials if t["passed"])

    @property
    def verdict(self) -> str:
        n = len(self.trials)
        if n == 0:
            return "not tested"
        if self.flips == n:
            return "confirmed"
        if self.flips * 2 > n:
            return "probable"
        return "no effect"

    def to_dict(self) -> dict[str, Any]:
        return {"step": self.step, "tool": self.tool, "trials": self.trials, "flips": self.flips, "verdict": self.verdict}


class NothingToBisect(Exception):
    pass


def candidate_steps(run: dict[str, Any]) -> list[dict[str, Any]]:
    """Tool results the agent read and could have relied on, earliest first."""
    return [
        s
        for s in run.get("steps", [])
        if s["type"] == "tool" and s.get("effectClass") == "read" and s.get("status") != "error"
    ]


def bisect_run(
    store: RunStore,
    source: dict[str, Any],
    checks: list[Callable[..., Any]],
    fork_runner: ForkRunner,
    *,
    checks_name: str = "checks",
    repeats: int = 1,
    stop_at_first: bool = True,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    say = on_progress or (lambda _msg: None)
    base = run_checks(store, source, checks)
    if all(r.passed for r in base):
        raise NothingToBisect("this run already passes its checks; there is no failure to explain")

    candidates: list[Candidate] = []
    for step in candidate_steps(source):
        cand = Candidate(step=step["n"], tool=step["name"])
        candidates.append(cand)
        for attempt in range(1, repeats + 1):
            say(f"step {cand.step} ({cand.tool}): try {attempt}/{repeats}, removing its result")
            fork = fork_runner(cand.step, ABLATED_RESULT)
            results = run_checks(store, fork, checks)
            fork["verdict"] = verdict(results)
            fork["purpose"] = "bisect"
            store.save_run(fork)
            passed = all(r.passed for r in results)
            cand.trials.append({"runId": fork["runId"], "passed": passed})
            say(f"step {cand.step}: {'FAIL -> PASS' if passed else 'still FAIL'}")
        if stop_at_first and cand.verdict in ("confirmed", "probable"):
            break

    root = next((c for c in candidates if c.verdict == "confirmed"), None) or next(
        (c for c in candidates if c.verdict == "probable"), None
    )
    report = {
        "createdAt": now_iso(),
        "method": "ablation: replace one tool result with 'data unavailable', re-run live, re-check",
        "checks": checks_name,
        "repeats": repeats,
        "candidates": [c.to_dict() for c in candidates],
        "untested": [s["n"] for s in candidate_steps(source) if s["n"] not in {c.step for c in candidates}],
        "rootCause": (
            {"step": root.step, "tool": root.tool, "verdict": root.verdict, "flips": root.flips, "tries": len(root.trials)}
            if root
            else None
        ),
    }
    source["verdict"] = verdict(base)
    source["bisect"] = report
    store.save_run(source)
    return report
