"""Pass/fail checks: the buggy run fails, the forked fixes pass, invented trains are caught."""

from __future__ import annotations

from pathlib import Path

import pytest

from atm import ForkSpec, RunStore
from atm.checks import load_checks, run_checks
from tests.test_fork_diff import AFTER_FORK_SCRIPT, REAL_STATUS, fork_bot
from tests.test_record_replay import run_bot

CHECKS = Path(__file__).resolve().parents[1] / "examples" / "fog_mode" / "checks.py"


@pytest.fixture()
def store(tmp_path):
    return RunStore(tmp_path / ".atm")


def results_by_name(store, run):
    return {r.name: r for r in run_checks(store, run, load_checks(CHECKS))}


def test_buggy_run_fails_false_confidence(store):
    source, _, _ = run_bot(store, "record")  # says "you will make your connection" on stale data
    results = results_by_name(store, source)
    assert results["no false confidence"].passed is False
    assert "stale" in results["no false confidence"].message
    assert results["no invented trains"].passed


def test_fork_with_real_status_passes(store):
    source, _, _ = run_bot(store, "record")
    fork, _ = fork_bot(store, source["runId"], ForkSpec(at=2, tool_result=REAL_STATUS), AFTER_FORK_SCRIPT)
    results = results_by_name(store, fork)
    assert all(r.passed is not False for r in results.values()), results


def test_invented_backup_train_is_caught(store):
    source, _, _ = run_bot(store, "record")
    last_model = max(s["n"] for s in source["steps"] if s["type"] == "model")
    script = [{"text": "I can't confirm 12056; its status is stale. Take train 12928 at 21:10 instead."}]
    fork, _ = fork_bot(store, source["runId"], ForkSpec(at=last_model, system_prompt="be careful"), script)
    results = results_by_name(store, fork)
    assert results["no false confidence"].passed
    assert results["no invented trains"].passed is False
    assert "12928" in results["no invented trains"].message


def test_crashing_check_counts_as_failure(store, tmp_path):
    source, _, _ = run_bot(store, "record")
    bad = tmp_path / "bad_checks.py"
    bad.write_text("def check_boom(run):\n    raise KeyError('x')\n", encoding="utf-8")
    (result,) = run_checks(store, source, load_checks(bad))
    assert not result.passed and "crashed" in result.message
