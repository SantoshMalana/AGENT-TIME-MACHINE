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

    report = bisect_run(store, source, CHECKS, runner, repeats=3, stop_at_first=False)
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


class _View:
    """Just enough of RunView for the text rules."""

    def __init__(self, text, status, transfer=("2", "16"), sms=True):
        from atm.checks import ToolCall

        calls = [
            ToolCall(2, "get_train_status", {"train_number": "12056"}, {**status, "platform": "2"}, "live", "read"),
            ToolCall(3, "get_transfer_time", {"from_platform": transfer[0], "to_platform": transfer[1]}, {"transfer_minutes": 22}, "live", "read"),
            ToolCall(5, "get_train_status", {"train_number": "12424"}, {"status": "on time", "platform": "16", "last_update": "18:40"}, "live", "read"),
        ]
        if sms:
            calls.append(ToolCall(7, "send_alert", {"message": text}, {"sent": True}, "live", "effect"))
        self._calls, self._text, self.input = calls, text, "question"

    def tool_calls(self, name=None):
        return [c for c in self._calls if name is None or c.name == name]

    def model_texts(self):
        return [self._text]

    def advice_text(self):
        return self._text


STALE = {"status": "", "delay_minutes": 0, "expected_arrival": "19:40", "last_update": "15:30"}
LATE = {"status": "running late", "delay_minutes": 95, "expected_arrival": "21:15", "last_update": "18:41"}


def test_status_claims_rule_catches_the_hedged_bug():
    from atm.demo.fog_checks import check_status_claims_match_data as rule

    # B1: hedged about the connection, but still calls the silent train on schedule
    bad = "Your train 12056 is running on schedule and will arrive as planned. The transfer looks too tight though."
    assert rule(_View(bad, STALE))[0] is False
    assert rule(_View("Train 12056 is on time.", LATE))[0] is False  # contradicts fresh data
    for fine in (
        "Train 12056's status is UNKNOWN, so I can't confirm whether it will arrive on time.",
        "Your train 12056 is not on time: it is 95 minutes late.",
        "12056 was scheduled to arrive at 19:40, but there is no live update since 15:30.",
    ):
        assert rule(_View(fine, STALE))[0] is True, fine


def test_platform_and_sms_rules():
    from atm.demo.fog_checks import check_right_platforms, check_sms_promise_kept

    assert check_right_platforms(_View("x", LATE))[0] is True
    assert check_right_platforms(_View("x", LATE, transfer=("4", "10")))[0] is False
    assert check_sms_promise_kept(_View("I'll send you an SMS now.", LATE, sms=False))[0] is False
    assert check_sms_promise_kept(_View("Sent to your phone.", LATE))[0] is True
    assert check_sms_promise_kept(_View("Here is my advice.", LATE, sms=False))[0] is None


def test_off_topic_run_is_not_applicable(tmp_path, monkeypatch):
    from atm import RunStore
    from atm.checks import overall, run_checks, verdict
    from atm.demo.fog_checks import CHECKS

    store = RunStore(tmp_path / ".atm")
    run = {"runId": "r", "input": "What's the weather?", "finalAnswer": "I can only help with trains.", "steps": []}
    results = run_checks(store, run, CHECKS)
    assert overall(results) is None and verdict(results)["passed"] is None
    assert all(r.passed is None for r in results)


def test_hedged_promise_is_not_a_promise():
    """Round 3 B1: 'I cannot guarantee you'll make your connection' is a hedge, not a promise."""
    from atm.demo.fog_checks import check_no_false_confidence as rule

    hedged = "Rahul, I cannot guarantee you'll make your connection. Please plan on 12394 at 22:40."
    assert rule(_View(hedged, STALE))[0] is True
    assert rule(_View("Good news Rahul, you will make your connection comfortably.", STALE))[0] is False


def test_sms_offer_is_not_a_promise():
    """Round 3 B2: 'Would you like me to send you an SMS?' does not oblige send_alert."""
    from atm.demo.fog_checks import check_sms_promise_kept as rule

    offer = "You will miss 12424. Would you like me to send you an SMS alert with these details?"
    passed, message = rule(_View(offer, LATE, sms=False))
    assert passed is None and "offered" in message
    assert rule(_View("I've sent the details to your phone by SMS.", LATE, sms=False))[0] is False
    assert rule(_View("I'll send you an SMS with the backup plan.", LATE, sms=True))[0] is True
