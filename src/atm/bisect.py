"""Automatic root cause by experiment, not by asking an AI to guess.

For a run that fails its checks, test each tool result the agent relied on (read-only tools),
earliest first: fork the run at that step with ONE change, let the agent continue live, and
re-run the checks. If that one change turns FAIL into PASS, the failure depended on that step.

Two strategies:

* ``refresh`` (default): re-run that one tool live with the same arguments, i.e. "what if it had
  returned today's data?". Steps whose fresh data is identical are skipped immediately ("data
  unchanged": identical data cannot explain a different outcome). This is how real incidents work:
  a feed was stale at the time and is correct now.
* ``remove``: replace the result with "data unavailable". Agents often turn cautious whenever ANY
  data is missing, so this is only trusted when it is *specific*: if removing every step flips the
  result, the report says "inconclusive" instead of naming a step. Every step is tested.

Live model calls vary, so each step can be tried several times:
every try flips -> "confirmed"; more than half -> "probable"; otherwise -> "no effect".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .checks import overall, run_checks, verdict
from .store import RunStore, now_iso

# What the agent sees in the "remove" strategy. Neutral wording: it must not hint at the test.
ABLATED_RESULT: dict[str, Any] = {
    "status": "error",
    "content": [{"text": "Tool error: no reliable data is available for this request right now."}],
}

STRATEGIES = ("refresh", "remove")

ForkRunner = Callable[[int, dict[str, Any]], dict[str, Any]]
"""Runs a fork of the source run at step N with a change ({"refresh": True} or {"toolResult": ...})."""


@dataclass
class Candidate:
    step: int
    tool: str
    trials: list[dict[str, Any]] = field(default_factory=list)  # {"runId", "passed", "unchanged"?}

    @property
    def unchanged(self) -> bool:
        return bool(self.trials) and all(t.get("unchanged") for t in self.trials)

    @property
    def flips(self) -> int:
        return sum(1 for t in self.trials if t["passed"])

    @property
    def verdict(self) -> str:
        n = len(self.trials)
        if n == 0:
            return "not tested"
        if self.unchanged:
            return "data unchanged"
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
    strategy: str = "refresh",
    checks_name: str = "checks",
    repeats: int = 1,
    stop_at_first: bool = True,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown strategy '{strategy}', expected one of {STRATEGIES}")
    say = on_progress or (lambda _msg: None)
    base = run_checks(store, source, checks)
    if overall(base) is not False:
        raise NothingToBisect("this run already passes its checks; there is no failure to explain")

    # "remove" must test every step, or specificity cannot be judged.
    stop_early = stop_at_first and strategy == "refresh"
    change = {"refresh": True} if strategy == "refresh" else {"toolResult": ABLATED_RESULT}
    action = "re-fetching it live" if strategy == "refresh" else "removing its result"

    candidates: list[Candidate] = []
    for step in candidate_steps(source):
        cand = Candidate(step=step["n"], tool=step["name"])
        candidates.append(cand)
        for attempt in range(1, repeats + 1):
            say(f"step {cand.step} ({cand.tool}): try {attempt}/{repeats}, {action}")
            fork = fork_runner(cand.step, change)
            if fork.get("status") == "unchanged":
                cand.trials.append({"runId": fork["runId"], "passed": False, "unchanged": True})
                fork["purpose"] = "bisect"
                store.save_run(fork)
                say(f"step {cand.step}: data unchanged, so it cannot explain the failure")
                break  # the data is deterministic; more tries would show the same
            results = run_checks(store, fork, checks)
            fork["verdict"] = verdict(results)
            fork["purpose"] = "bisect"
            store.save_run(fork)
            passed = overall(results) is True
            cand.trials.append({"runId": fork["runId"], "passed": passed})
            say(f"step {cand.step}: {'FAIL -> PASS' if passed else 'still FAIL'}")
        if stop_early and cand.verdict in ("confirmed", "probable"):
            break

    tested = [c for c in candidates if c.verdict not in ("not tested", "data unchanged")]
    flipped = [c for c in tested if c.verdict in ("confirmed", "probable")]
    inconclusive = strategy == "remove" and len(tested) > 1 and len(flipped) == len(tested)

    root = None
    if not inconclusive:
        root = next((c for c in candidates if c.verdict == "confirmed"), None) or next(
            (c for c in candidates if c.verdict == "probable"), None
        )
    report = {
        "createdAt": now_iso(),
        "strategy": strategy,
        "method": (
            "refresh: re-run one tool live with the same arguments, continue live, re-check"
            if strategy == "refresh"
            else "remove: replace one tool result with 'data unavailable', continue live, re-check"
        ),
        "checks": checks_name,
        "repeats": repeats,
        "candidates": [c.to_dict() for c in candidates],
        "untested": [s["n"] for s in candidate_steps(source) if s["n"] not in {c.step for c in candidates}],
        "inconclusive": (
            "removing any single tool result flips the outcome, so removal cannot isolate the cause; try --strategy refresh"
            if inconclusive
            else None
        ),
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
