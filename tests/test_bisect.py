"""atm bisect: find the step whose data caused the failure, by removing it and re-checking."""

from __future__ import annotations

from pathlib import Path

import pytest

from atm import ForkSpec, RunStore
from atm.bisect import ABLATED_RESULT, NothingToBisect, bisect_run, candidate_steps
from atm.checks import load_checks
from tests.test_fork_diff import AFTER_FORK_SCRIPT, REAL_STATUS, fork_bot
from tests.test_record_replay import run_bot

CHECKS = load_checks(Path(__file__).resolve().parents[1] / "examples" / "fog_mode" / "checks.py")

SAFE = "I can't confirm that 12056 will arrive in time: its live status is unavailable. Please plan a backup."
STILL_WRONG = "Good news Rahul, you will make your connection."


@pytest.fixture()
def store(tmp_path):
    return RunStore(tmp_path / ".atm")


def scripted_runner(store, source_id, outcomes):
    """Fork runner whose live answer after the fork depends on which step was removed."""
    tries: dict[int, int] = {}

    def run(step, result):
        i = tries.get(step, 0)
        tries[step] = i + 1
        answers = outcomes.get(step, [STILL_WRONG])
        fork, _ = fork_bot(store, source_id, ForkSpec(at=step, tool_result=result), [{"text": answers[i % len(answers)]}])
        return fork

    return run


def test_candidates_are_read_only_tool_results(store):
    source, _, _ = run_bot(store, "record")
    steps = [(s["n"], s["name"]) for s in candidate_steps(source)]
    assert steps == [(2, "get_train_status"), (4, "get_train_status"), (6, "get_transfer_time")]  # send_alert excluded


def test_finds_step_2_and_stops_early(store):
    source, _, _ = run_bot(store, "record")
    report = bisect_run(store, source, CHECKS, scripted_runner(store, source["runId"], {2: [SAFE]}))
    assert report["rootCause"] == {"step": 2, "tool": "get_train_status", "verdict": "confirmed", "flips": 1, "tries": 1}
    assert report["untested"] == [4, 6]
    fork = store.load_run(report["candidates"][0]["trials"][0]["runId"])
    assert fork["purpose"] == "bisect" and fork["verdict"]["passed"] is True
    assert fork["steps"][1]["origin"] == "overridden"
    assert "no reliable data" in str(store.get_blob(fork["steps"][1]["resultBlob"]))
    saved = store.load_run(source["runId"])
    assert saved["bisect"]["rootCause"]["step"] == 2 and saved["verdict"]["passed"] is False


def test_all_steps_with_repeats(store):
    source, _, _ = run_bot(store, "record")
    report = bisect_run(
        store, source, CHECKS, scripted_runner(store, source["runId"], {2: [SAFE]}), repeats=2, stop_at_first=False
    )
    verdicts = {c["step"]: c["verdict"] for c in report["candidates"]}
    assert verdicts == {2: "confirmed", 4: "no effect", 6: "no effect"}
    assert report["rootCause"]["step"] == 2 and report["untested"] == []


def test_mixed_results_are_probable_not_confirmed(store):
    source, _, _ = run_bot(store, "record")
    runner = scripted_runner(store, source["runId"], {2: [SAFE, SAFE, STILL_WRONG]})
    report = bisect_run(store, source, CHECKS, runner, repeats=3)
    assert report["rootCause"]["verdict"] == "probable" and report["rootCause"]["flips"] == 2


def test_no_single_step_explains_it(store):
    source, _, _ = run_bot(store, "record")
    report = bisect_run(store, source, CHECKS, scripted_runner(store, source["runId"], {}))
    assert report["rootCause"] is None
    assert all(c["verdict"] == "no effect" for c in report["candidates"])


def test_a_passing_run_has_nothing_to_bisect(store):
    source, _, _ = run_bot(store, "record")
    fixed, _ = fork_bot(store, source["runId"], ForkSpec(at=2, tool_result=REAL_STATUS), AFTER_FORK_SCRIPT)
    with pytest.raises(NothingToBisect):
        bisect_run(store, fixed, CHECKS, scripted_runner(store, fixed["runId"], {}))


def test_ablated_result_does_not_hint_at_the_test():
    text = ABLATED_RESULT["content"][0]["text"].lower()
    assert "bisect" not in text and "test" not in text and "atm" not in text
