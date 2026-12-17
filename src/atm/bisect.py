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

Live model calls vary, so a flip on its own proves little: maybe the agent would have passed
anyway, just by being rerun. So every step that flips also gets a **control group** (placebo):
the same fork with the step's ORIGINAL data, run the same number of times. The two groups are
compared with Fisher's exact test:

* "confirmed": the change beats the control with p <= 0.05 (3/3 vs 0/3 gives p = 0.05);
* "probable": most tries flip, but the evidence is not yet significant;
* "flaky": reruns with the SAME data pass about as often, so the failure is model randomness,
  not this step's data;
* "no effect": the change does not fix it; "data unchanged": fresh data was identical.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import comb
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

SIGNIFICANCE = 0.05


def fisher_one_sided(a: int, b: int, c: int, d: int) -> float:
    """P(treatment passes at least `a` times by chance) for the 2x2 table [[a, b], [c, d]].

    Rows: treatment (a passed, b failed) and control (c passed, d failed). Exact
    hypergeometric tail, so it is valid for the tiny samples a debugger can afford.
    """
    n1, n2, k = a + b, c + d, a + c
    total = comb(n1 + n2, k)
    if total == 0:
        return 1.0
    hi = min(n1, k)
    return sum(comb(n1, x) * comb(n2, k - x) for x in range(a, hi + 1)) / total


@dataclass
class Candidate:
    step: int
    tool: str
    trials: list[dict[str, Any]] = field(default_factory=list)  # {"runId", "passed", "unchanged"?}
    placebo: list[dict[str, Any]] | None = None  # same fork with the ORIGINAL data: the control group

    @property
    def unchanged(self) -> bool:
        return bool(self.trials) and all(t.get("unchanged") for t in self.trials)

    @property
    def flips(self) -> int:
        return sum(1 for t in self.trials if t["passed"])

    @property
    def placebo_passes(self) -> int:
        return sum(1 for t in self.placebo or [] if t["passed"])

    @property
    def p_value(self) -> float | None:
        if not self.placebo or not self.trials or self.unchanged:
            return None
        n, m = len(self.trials), len(self.placebo)
        return fisher_one_sided(self.flips, n - self.flips, self.placebo_passes, m - self.placebo_passes)

    @property
    def verdict(self) -> str:
        n = len(self.trials)
        if n == 0:
            return "not tested"
        if self.unchanged:
            return "data unchanged"
        if self.flips == 0:
            return "no effect"
        if self.placebo is None:  # no control group: the older, weaker rule
            if self.flips == n:
                return "confirmed"
            return "probable" if self.flips * 2 > n else "no effect"
        if self.placebo and self.placebo_passes * len(self.trials) >= self.flips * len(self.placebo):
            return "flaky"  # the same data passes just as often: randomness, not this step
        p = self.p_value
        if p is not None and p <= SIGNIFICANCE + 1e-12:
            return "confirmed"
        return "probable" if self.flips * 2 > n else "no effect"

    def to_dict(self) -> dict[str, Any]:
        out = {"step": self.step, "tool": self.tool, "trials": self.trials, "flips": self.flips, "verdict": self.verdict}
        if self.placebo is not None:
            p = self.p_value
            out.update({"placebo": self.placebo, "placeboPasses": self.placebo_passes, "pValue": None if p is None else round(p, 4)})
        return out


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
    placebo: bool = True,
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

    def trial(step: int, change: dict[str, Any], purpose: str) -> dict[str, Any] | None:
        fork = fork_runner(step, change)
        fork["purpose"] = purpose
        if fork.get("status") == "unchanged":
            store.save_run(fork)
            return {"runId": fork["runId"], "passed": False, "unchanged": True}
        results = run_checks(store, fork, checks)
        fork["verdict"] = verdict(results)
        store.save_run(fork)
        return {"runId": fork["runId"], "passed": overall(results) is True}

    candidates: list[Candidate] = []
    for step in candidate_steps(source):
        cand = Candidate(step=step["n"], tool=step["name"])
        candidates.append(cand)
        for attempt in range(1, repeats + 1):
            say(f"step {cand.step} ({cand.tool}): try {attempt}/{repeats}, {action}")
            result = trial(cand.step, change, "bisect")
            cand.trials.append(result)
            if result.get("unchanged"):
                say(f"step {cand.step}: data unchanged, so it cannot explain the failure")
                break  # the data is deterministic; more tries would show the same
            say(f"step {cand.step}: {'FAIL -> PASS' if result['passed'] else 'still FAIL'}")
        if placebo and cand.flips > 0:
            # Control group: the same fork, but with the step's ORIGINAL data. If these pass
            # too, the "fix" was just the model being rerun, not the change.
            recorded = store.get_blob(step["resultBlob"])
            original = {"content": recorded.get("content", []), "status": recorded.get("status", "success")}
            cand.placebo = []
            for attempt in range(1, len(cand.trials) + 1):
                say(f"step {cand.step}: control {attempt}/{len(cand.trials)}, same data rerun")
                cand.placebo.append(trial(cand.step, {"toolResult": original}, "bisect-control"))
            p = cand.p_value
            say(
                f"step {cand.step}: fixed {cand.flips}/{len(cand.trials)} vs control {cand.placebo_passes}/{len(cand.placebo)}"
                + (f", p = {p:.3f}" if p is not None else "")
            )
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
        "placebo": placebo,
        "flaky": [c.step for c in candidates if c.verdict == "flaky"],
        "candidates": [c.to_dict() for c in candidates],
        "untested": [s["n"] for s in candidate_steps(source) if s["n"] not in {c.step for c in candidates}],
        "inconclusive": (
            "removing any single tool result flips the outcome, so removal cannot isolate the cause; try --strategy refresh"
            if inconclusive
            else None
        ),
        "rootCause": (
            {
                "step": root.step,
                "tool": root.tool,
                "verdict": root.verdict,
                "flips": root.flips,
                "tries": len(root.trials),
                "placeboPasses": root.placebo_passes if root.placebo is not None else None,
                "placeboTries": len(root.placebo) if root.placebo is not None else None,
                "pValue": None if root.p_value is None else round(root.p_value, 4),
            }
            if root
            else None
        ),
    }
    source["verdict"] = verdict(base)
    source["bisect"] = report
    store.save_run(source)
    return report
