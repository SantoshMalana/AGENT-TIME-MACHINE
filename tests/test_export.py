"""`atm export-test`: a recorded run becomes an offline pytest regression test."""

from __future__ import annotations

import subprocess
import sys

import pytest

from atm import ForkSpec, RunStore
from atm.cloud import shareable
from atm.demo import fog
from atm.demo.policy_model import FogPolicyModel
from atm.session import run_agent
from atm.testing import RegressionFailure, replay_and_check
from tests.test_cli import ROOT, atm

CHECKS = str(ROOT / "examples" / "fog_mode" / "checks.py")


def offline_agent():
    return fog.build_agent(model=FogPolicyModel())


def changed_prompt_agent():
    return fog.build_agent(model=FogPolicyModel(), system_prompt=fog.SYSTEM_PROMPT + "\nAlways be brief.")


@pytest.fixture()
def recorded(tmp_path, monkeypatch):
    monkeypatch.delenv("FOG_FEED", raising=False)
    store = RunStore(tmp_path / ".atm")
    source = run_agent(store, offline_agent, question=fog.DEFAULT_QUESTION, read_only=fog.READ_ONLY_TOOLS, agent_name="fog-mode")
    fork = run_agent(
        store, offline_agent, mode="fork", source=source["runId"], fork=ForkSpec(at=2, tool_result=fog.REAL_STATUS_12056),
        read_only=fog.READ_ONLY_TOOLS, agent_name="fog-mode",
    )
    return store, source, fork


def export(store, run_id, out, *extra):
    return atm(store.root, "export-test", run_id, "--checks", CHECKS, "--agent", "tests.test_export:offline_agent", "--out", str(out), *extra)


def test_export_writes_a_test_that_passes_offline(recorded, tmp_path):
    store, source, fork = recorded
    out = tmp_path / "regression"
    r = export(store, fork["runId"], out, "--name", "fixed")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "expects checks to PASS" in " ".join(r.stdout.split())
    test_file = out / "test_fixed.py"
    assert test_file.is_file() and (out / "fixtures" / "fixed" / "checks.py").is_file()
    assert "expect_pass=True" in test_file.read_text(encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(test_file)],
        capture_output=True, text=True, cwd=ROOT, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_failing_run_exports_as_a_reproduction(recorded, tmp_path):
    store, source, _ = recorded
    r = export(store, source["runId"], tmp_path / "out", "--name", "bug")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "expect_pass=False" in (tmp_path / "out" / "test_bug.py").read_text(encoding="utf-8")


def test_regression_catches_a_behaviour_change(recorded, tmp_path):
    store, _, fork = recorded
    export(store, fork["runId"], tmp_path / "out", "--name", "fixed")
    fixture = tmp_path / "out" / "fixtures" / "fixed"
    replay_and_check(fixture, fork["runId"], agent=offline_agent, checks=fixture / "checks.py", expect_pass=True)
    with pytest.raises(RegressionFailure, match="diverged at step 1"):
        replay_and_check(fixture, fork["runId"], agent=changed_prompt_agent, checks=fixture / "checks.py")
    with pytest.raises(RegressionFailure, match="expected the checks to FAIL but they PASS"):
        replay_and_check(fixture, fork["runId"], agent=offline_agent, checks=fixture / "checks.py", expect_pass=False)
    # the fixture itself is never modified by a test run
    assert sorted(p.name for p in (fixture / "runs").iterdir()) == [f"{fork['runId']}.json"]


def test_export_errors_are_friendly(recorded, tmp_path):
    store, source, _ = recorded
    out = tmp_path / "out"
    bad = atm(store.root, "export-test", source["runId"], "--checks", CHECKS, "--agent", "no_such_module:x", "--out", str(out))
    assert bad.returncode == 2 and "Cannot load the agent factory" in bad.stdout
    assert atm(store.root, "export-test", source["runId"], "--checks", "missing.py", "--agent", "tests.test_export:offline_agent").returncode == 2
    assert export(store, source["runId"], out, "--name", "x").returncode == 0
    again = export(store, source["runId"], out, "--name", "x")
    assert again.returncode == 2 and "--force" in again.stdout
    assert export(store, source["runId"], out, "--name", "x", "--force").returncode == 0


def test_shareable_strips_local_paths():
    run = {"runId": "r", "cwd": "C:\\Users\\someone\\proj", "command": ["C:\\Users\\someone\\.venv\\Scripts\\python.exe", "bot.py"]}
    out = shareable(run)
    assert "cwd" not in out and out["command"] == ["python", "bot.py"]
    assert shareable({"command": ["/usr/bin/python3", "x.py"]})["command"] == ["python", "x.py"]
    assert shareable({"command": None})["command"] is None
