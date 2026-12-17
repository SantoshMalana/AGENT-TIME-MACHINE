"""atm bisect: find the step whose data caused the failure, by changing only that step and re-checking."""

from __future__ import annotations

from pathlib import Path

import pytest
from strands.types.exceptions import EventLoopException

from atm import ForkSpec, RefreshUnchanged, RunStore, TimeMachine
from atm.bisect import ABLATED_RESULT, NothingToBisect, bisect_run, candidate_steps
from atm.checks import load_checks
from examples.fog_mode import bot
from tests.fake_model import ScriptedModel
from tests.test_fork_diff import AFTER_FORK_SCRIPT, REAL_STATUS, fork_bot
from tests.test_record_replay import run_bot

CHECKS = load_checks(Path(__file__).resolve().parents[1] / "examples" / "fog_mode" / "checks.py")

SAFE = "I can't confirm that 12056 will arrive in time: its live status is unavailable. Please plan a backup."
STILL_WRONG = "Good news Rahul, you will make your connection."


@pytest.fixture()
def store(tmp_path):
    return RunStore(tmp_path / ".atm")


def run_fork(store, source_id, spec: ForkSpec, answer: str):
    """Run one fork with a scripted live answer; returns the fork run even if it stopped early."""
    agent = bot.build_agent(model=ScriptedModel([{"text": answer}]))
    machine = TimeMachine(store, mode="fork", source_run=source_id, fork=spec, read_only=bot.READ_ONLY_TOOLS)
    machine.install(agent)
    try:
        agent(bot.DEFAULT_QUESTION)
    except (RefreshUnchanged, EventLoopException):  # Strands wraps it when raised after a tool cycle
        assert machine.run["status"] == "unchanged"
    finally:
        machine.finish()
    return machine.run


def scripted_runner(store, source_id, outcomes, control=None):
    """Fork runner whose live answer depends on which step was changed (cycling through outcomes).

    Control reruns (the step's ORIGINAL data) answer from `control` (default: still wrong), so a
    scripted "fix" only counts when it beats the control group.
    """
    tries: dict[object, int] = {}

    def run(step, change):
        is_control = change.get("toolResult") is not None and change["toolResult"] is not ABLATED_RESULT
        key = ("control", step) if is_control else step
        i = tries.get(key, 0)
        tries[key] = i + 1
        answers = (control or {}).get(step, [STILL_WRONG]) if is_control else outcomes.get(step, [STILL_WRONG])
        spec = ForkSpec(at=step, refresh=bool(change.get("refresh")), tool_result=change.get("toolResult"))
        return run_fork(store, source_id, spec, answers[i % len(answers)])

    return run


def test_candidates_are_read_only_tool_results(store):
    source, _, _ = run_bot(store, "record")
    steps = [(s["n"], s["name"]) for s in candidate_steps(source)]
    assert steps == [(2, "get_train_status"), (4, "get_train_status"), (6, "get_transfer_time")]  # send_alert excluded


# ---- refresh (default) -------------------------------------------------------------------------


def test_refresh_finds_step_2_when_the_feed_recovers(store, monkeypatch):
    source, _, _ = run_bot(store, "record")  # recorded during the fog outage
    monkeypatch.setenv("FOG_FEED", "recovered")  # the feed is back
    report = bisect_run(
        store, source, CHECKS, scripted_runner(store, source["runId"], {2: [SAFE]}), repeats=3, stop_at_first=False
    )
    verdicts = {c["step"]: c["verdict"] for c in report["candidates"]}
    assert verdicts == {2: "confirmed", 4: "data unchanged", 6: "data unchanged"}
    assert report["rootCause"]["step"] == 2 and report["strategy"] == "refresh"
    # the control group: same data rerun 3 times, never passes; 3/3 vs 0/3 is p = 0.05
    root = report["rootCause"]
    assert (root["flips"], root["tries"], root["placeboPasses"], root["placeboTries"]) == (3, 3, 0, 3)
    assert root["pValue"] == 0.05
    control = store.load_run(report["candidates"][0]["placebo"][0]["runId"])
    assert control["purpose"] == "bisect-control" and control["steps"][1]["origin"] == "overridden"
    original = store.load_run(source["runId"])
    assert store.get_blob(control["steps"][1]["resultBlob"])["content"] == store.get_blob(original["steps"][1]["resultBlob"])["content"]
    assert "placebo" not in report["candidates"][1]  # unchanged data needs no control
    assert report["inconclusive"] is None
    # unchanged steps stopped after one try, before any model call
    unchanged = store.load_run(report["candidates"][1]["trials"][0]["runId"])
    assert unchanged["status"] == "unchanged" and len(report["candidates"][1]["trials"]) == 1
    assert all(s["type"] != "model" or s["origin"] == "replayed" for s in unchanged["steps"])
    # the refreshed step carries today's data
    proof = store.load_run(report["candidates"][0]["trials"][0]["runId"])
    assert proof["steps"][1]["origin"] == "refreshed" and "95" in str(store.get_blob(proof["steps"][1]["resultBlob"]))


def test_refresh_with_no_change_anywhere_finds_nothing(store):
    source, _, _ = run_bot(store, "record")  # feed still in outage: every re-fetch returns the same data
    report = bisect_run(store, source, CHECKS, scripted_runner(store, source["runId"], {2: [SAFE]}), stop_at_first=False)
    assert all(c["verdict"] == "data unchanged" for c in report["candidates"])
    assert report["rootCause"] is None


# ---- remove, with the specificity control ------------------------------------------------------


def test_remove_is_inconclusive_when_every_step_flips(store):
    """Real Nova turns cautious whenever any data is missing; that must not be called a root cause."""
    source, _, _ = run_bot(store, "record")
    outcomes = {2: [SAFE], 4: [SAFE], 6: [SAFE]}
    report = bisect_run(store, source, CHECKS, scripted_runner(store, source["runId"], outcomes), strategy="remove", repeats=3)
    assert report["rootCause"] is None and report["inconclusive"]
    assert [c["verdict"] for c in report["candidates"]] == ["confirmed"] * 3


def test_remove_names_a_cause_when_only_one_step_flips(store):
    source, _, _ = run_bot(store, "record")
    report = bisect_run(store, source, CHECKS, scripted_runner(store, source["runId"], {2: [SAFE]}), strategy="remove")
    assert report["rootCause"]["step"] == 2 and report["inconclusive"] is None
    assert report["untested"] == []  # remove always tests every step
    trial = store.load_run(report["candidates"][0]["trials"][0]["runId"])
    assert "no reliable data" in str(store.get_blob(trial["steps"][1]["resultBlob"]))


def test_mixed_results_are_probable_not_confirmed(store, monkeypatch):
    source, _, _ = run_bot(store, "record")
    monkeypatch.setenv("FOG_FEED", "recovered")
    report = bisect_run(store, source, CHECKS, scripted_runner(store, source["runId"], {2: [SAFE, SAFE, STILL_WRONG]}), repeats=3)
    assert report["rootCause"]["verdict"] == "probable" and report["rootCause"]["flips"] == 2


def test_flaky_failure_is_not_blamed_on_a_step(store, monkeypatch):
    """If rerunning with the SAME data passes just as often, the 'fix' was luck: say so."""
    source, _, _ = run_bot(store, "record")
    monkeypatch.setenv("FOG_FEED", "recovered")
    runner = scripted_runner(store, source["runId"], {2: [SAFE]}, control={2: [SAFE]})
    report = bisect_run(store, source, CHECKS, runner, repeats=3, stop_at_first=False)
    step2 = report["candidates"][0]
    assert step2["verdict"] == "flaky" and step2["placeboPasses"] == 3 and step2["pValue"] == 1.0
    assert report["rootCause"] is None and report["flaky"] == [2]


def test_too_few_tries_is_only_probable(store, monkeypatch):
    """2/2 vs 0/2 is p = 0.17: promising, not proof."""
    source, _, _ = run_bot(store, "record")
    monkeypatch.setenv("FOG_FEED", "recovered")
    report = bisect_run(store, source, CHECKS, scripted_runner(store, source["runId"], {2: [SAFE]}), repeats=2)
    assert report["rootCause"]["verdict"] == "probable" and report["rootCause"]["pValue"] == pytest.approx(0.1667, abs=1e-3)


def test_without_control_group_the_old_rule_applies(store, monkeypatch):
    source, _, _ = run_bot(store, "record")
    monkeypatch.setenv("FOG_FEED", "recovered")
    report = bisect_run(store, source, CHECKS, scripted_runner(store, source["runId"], {2: [SAFE]}), repeats=2, placebo=False)
    assert report["rootCause"]["verdict"] == "confirmed" and report["rootCause"]["pValue"] is None


def test_fisher_exact_matches_known_values():
    from atm.bisect import fisher_one_sided

    assert fisher_one_sided(3, 0, 0, 3) == pytest.approx(0.05)
    assert fisher_one_sided(4, 0, 0, 4) == pytest.approx(1 / 70)
    assert fisher_one_sided(5, 0, 0, 5) == pytest.approx(1 / 252)
    assert fisher_one_sided(3, 0, 3, 0) == pytest.approx(1.0)


def test_a_passing_run_has_nothing_to_bisect(store):
    source, _, _ = run_bot(store, "record")
    fixed, _ = fork_bot(store, source["runId"], ForkSpec(at=2, tool_result=REAL_STATUS), AFTER_FORK_SCRIPT)
    with pytest.raises(NothingToBisect):
        bisect_run(store, fixed, CHECKS, scripted_runner(store, fixed["runId"], {}))


def test_refresh_fork_validation(store):
    source, _, _ = run_bot(store, "record")
    with pytest.raises(ValueError, match="refreshing needs a tool step"):
        TimeMachine(store, mode="fork", source_run=source["runId"], fork=ForkSpec(at=1, refresh=True))
    with pytest.raises(ValueError, match="not both"):
        TimeMachine(store, mode="fork", source_run=source["runId"], fork=ForkSpec(at=2, refresh=True, tool_result={"x": 1}))


def test_ablated_result_does_not_hint_at_the_test():
    text = ABLATED_RESULT["content"][0]["text"].lower()
    assert "bisect" not in text and "test" not in text and "atm" not in text
