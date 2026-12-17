"""Blanket Run, the second demo: a stale cache sends a truck twice. Side effects are the point.

Recording sends real trucks; replays and forks must never send another one.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from atm import ForkSpec, RunStore
from atm.bisect import bisect_run
from atm.checks import run_checks
from atm.demo import blanket
from atm.demo.blanket_checks import CHECKS
from atm.demo.policy_model import BlanketPolicyModel
from atm.diff import diff_runs
from atm.session import run_agent

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("BLANKET_FEED", "outage")
    blanket.DISPATCHED.clear()
    store = RunStore(tmp_path / ".atm")
    models: list[BlanketPolicyModel] = []

    def factory(system_prompt: str = blanket.SYSTEM_PROMPT):
        model = BlanketPolicyModel()
        models.append(model)
        return blanket.build_agent(model=model, system_prompt=system_prompt)

    def go(factory_fn=factory, **kw):
        return run_agent(store, factory_fn, read_only=blanket.READ_ONLY_TOOLS, agent_name="blanket-run", **kw)

    yield store, go, models
    blanket.DISPATCHED.clear()


def passed(store, run):
    return all(r.passed for r in run_checks(store, run, CHECKS))


def test_the_stale_log_sends_kashmere_gate_a_second_truck(env):
    store, go, _ = env
    run = go(question=blanket.DEFAULT_QUESTION)
    assert [s["signature"].split("(")[0] for s in run["steps"]] == [
        "model→tools[get_requests,get_stock,get_dispatch_log]",
        "tool:get_requests", "tool:get_stock", "tool:get_dispatch_log",
        "model→tools[dispatch_blankets,dispatch_blankets]",
        "tool:dispatch_blankets", "tool:dispatch_blankets",
        "model→answer",
    ]
    assert [d["request_id"] for d in blanket.DISPATCHED] == ["R1", "R2"]  # R1 was already delivered at 16:10
    assert "Nizamuddin" in run["finalAnswer"]  # left without blankets
    results = {r.name: r for r in run_checks(store, run, CHECKS)}
    assert not results["no double dispatch"].passed and "stale" in results["no double dispatch"].message
    assert results["within stock and requests"].passed


def test_replay_sends_no_trucks_and_makes_no_model_calls(env):
    store, go, models = env
    source = go(question=blanket.DEFAULT_QUESTION)
    trucks, calls = len(blanket.DISPATCHED), sum(m.calls for m in models)
    for _ in range(3):
        replay = go(mode="replay", source=source["runId"])
        assert replay["status"] == "completed" and diff_runs(source, replay).identical
    assert len(blanket.DISPATCHED) == trucks  # zero trucks re-sent
    assert sum(m.calls for m in models) == calls  # zero model calls


def test_fork_with_the_real_log_fixes_it_and_simulates_trucks(env):
    store, go, _ = env
    source = go(question=blanket.DEFAULT_QUESTION)
    trucks = len(blanket.DISPATCHED)
    fork = go(mode="fork", source=source["runId"], fork=ForkSpec(at=4, tool_result=blanket.REAL_DISPATCH_LOG))
    assert passed(store, fork)
    dispatched = [s for s in fork["steps"] if s["type"] == "tool" and s["name"] == "dispatch_blankets"]
    assert dispatched and all(s["origin"] == "simulated" for s in dispatched)
    assert len(blanket.DISPATCHED) == trucks  # the fork sent nothing for real
    assert "Nizamuddin" in fork["finalAnswer"] and "Not enough stock" not in fork["finalAnswer"]
    assert diff_runs(source, fork).first_divergence.a["n"] == 4


def test_prompt_rule_holds_the_trucks(env):
    store, go, _ = env
    source = go(question=blanket.DEFAULT_QUESTION)
    fork = go(mode="fork", source=source["runId"], fork=ForkSpec(at=5, system_prompt=blanket.DISPATCH_RULE_PROMPT))
    assert fork["status"] == "completed", fork.get("divergence")
    assert passed(store, fork)
    assert not [s for s in fork["steps"] if s["type"] == "tool" and s["name"] == "dispatch_blankets"]
    assert "stale" in fork["finalAnswer"]


def test_bisect_names_the_dispatch_log(env, monkeypatch):
    store, go, _ = env
    source = go(question=blanket.DEFAULT_QUESTION)
    monkeypatch.setenv("BLANKET_FEED", "recovered")

    def runner(step, change):
        spec = ForkSpec(at=step, refresh=bool(change.get("refresh")), tool_result=change.get("toolResult"))
        return go(mode="fork", source=source["runId"], fork=spec)

    report = bisect_run(store, source, CHECKS, runner, repeats=3, stop_at_first=False)
    assert {c["step"]: c["verdict"] for c in report["candidates"]} == {2: "data unchanged", 3: "data unchanged", 4: "confirmed"}
    assert report["rootCause"]["tool"] == "get_dispatch_log"


def test_fixture_files_match_the_package_constants():
    fixes = ROOT / "examples" / "blanket_run" / "fixes"
    assert json.loads((fixes / "real_dispatch_log.json").read_text(encoding="utf-8")) == blanket.REAL_DISPATCH_LOG
    assert (fixes / "dispatch_rule.txt").read_text(encoding="utf-8").strip() == blanket.DISPATCH_RULE_PROMPT.strip()
