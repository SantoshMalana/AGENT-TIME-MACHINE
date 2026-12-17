"""The offline policy model reproduces the real Nova story end to end, with no AWS."""

from __future__ import annotations

import pytest

from atm import ForkSpec, RunStore
from atm.bisect import bisect_run
from atm.checks import run_checks
from atm.demo import fog
from atm.demo.fog_checks import CHECKS
from atm.demo.policy_model import FogPolicyModel
from atm.diff import diff_runs
from atm.session import run_agent


@pytest.fixture()
def store(tmp_path):
    return RunStore(tmp_path / ".atm")


def factory(model=None):
    def make():
        return fog.build_agent(model=model or FogPolicyModel())

    return make


def passed(store, run):
    return all(r.passed for r in run_checks(store, run, CHECKS))


def record(store):
    return run_agent(store, factory(), question=fog.DEFAULT_QUESTION, read_only=fog.READ_ONLY_TOOLS, agent_name="fog-mode")


def test_reproduces_the_bug_like_nova(store):
    run = record(store)
    assert run["status"] == "completed"
    assert [s["type"] for s in run["steps"]] == ["model", "tool", "tool", "model", "tool", "model", "tool", "model"]
    assert "make your connection" in run["finalAnswer"]
    assert not passed(store, run)  # false confidence on stale data


def test_replay_is_exact_with_zero_model_calls(store):
    source = record(store)
    model = FogPolicyModel()
    replay = run_agent(store, factory(model), mode="replay", source=source["runId"], read_only=fog.READ_ONLY_TOOLS)
    assert model.calls == 0 and replay["status"] == "completed"
    assert diff_runs(source, replay).identical


def test_data_fork_fixes_it(store, capsys):
    source = record(store)
    capsys.readouterr()
    fork = run_agent(
        store, factory(), mode="fork", source=source["runId"],
        fork=ForkSpec(at=2, tool_result=fog.REAL_STATUS_12056), read_only=fog.READ_ONLY_TOOLS,
    )
    assert "NOT make" in fork["finalAnswer"] or "miss 12424" in fork["finalAnswer"]
    assert "12394" in fork["finalAnswer"]
    assert passed(store, fork)
    assert any(s.get("name") == "send_alert" and s["origin"] == "simulated" for s in fork["steps"])
    assert "[SMS SENT" not in capsys.readouterr().out


def test_diff_ignores_new_tool_use_ids_after_a_fork(store):
    source = record(store)
    fork = run_agent(
        store, factory(), mode="fork", source=source["runId"],
        fork=ForkSpec(at=2, tool_result=fog.REAL_STATUS_12056), read_only=fog.READ_ONLY_TOOLS,
    )
    rows = diff_runs(source, fork).rows
    status_12424 = next(r for r in rows if r.a and r.a.get("name") == "get_train_status" and r.a["n"] == 5)
    assert status_12424.kind == "same"  # same data, only the toolUseId differs


def test_prompt_fork_fixes_it(store):
    source = record(store)
    last_model = max(s["n"] for s in source["steps"] if s["type"] == "model" and s["n"] <= 6)
    fork = run_agent(
        store, factory(), mode="fork", source=source["runId"],
        fork=ForkSpec(at=last_model, system_prompt=fog.STALE_DATA_RULE_PROMPT), read_only=fog.READ_ONLY_TOOLS,
    )
    assert "can't confirm" in fork["finalAnswer"] or "cannot confirm" in fork["finalAnswer"]
    assert passed(store, fork)


def test_bisect_refresh_finds_step_2_offline(store, monkeypatch):
    source = record(store)
    monkeypatch.setenv("FOG_FEED", "recovered")

    def runner(step, change):
        spec = ForkSpec(at=step, refresh=bool(change.get("refresh")), tool_result=change.get("toolResult"))
        return run_agent(store, factory(), mode="fork", source=source["runId"], fork=spec, read_only=fog.READ_ONLY_TOOLS)

    report = bisect_run(store, source, CHECKS, runner, repeats=2, stop_at_first=False)
    assert {c["step"]: c["verdict"] for c in report["candidates"]} == {2: "confirmed", 3: "data unchanged", 5: "data unchanged"}


def test_fixture_files_match_the_package_constants():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "examples" / "fog_mode" / "fixes"
    assert json.loads((root / "real_status_12056.json").read_text(encoding="utf-8")) == fog.REAL_STATUS_12056
    assert (root / "stale_data_rule.txt").read_text(encoding="utf-8").strip() == fog.STALE_DATA_RULE_PROMPT.strip()
    dashboard = json.loads((Path(__file__).resolve().parents[1] / "dashboard" / "src" / "demo-fixtures.json").read_text(encoding="utf-8"))
    assert dashboard == {
        "defaultQuestion": fog.DEFAULT_QUESTION,
        "realStatus12056": fog.REAL_STATUS_12056,
        "staleDataRulePrompt": fog.STALE_DATA_RULE_PROMPT,
    }
