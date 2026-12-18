"""End to end through the real CLI, as a user runs it: subprocesses, env vars, exit codes and errors."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BOT = str(ROOT / "tests" / "scripted_bot.py")
FIX = str(ROOT / "examples" / "fog_mode" / "fixes" / "real_status_12056.json")
CHECKS = str(ROOT / "examples" / "fog_mode" / "checks.py")


def atm(store: Path, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "COLUMNS": "160", "PYTHONIOENCODING": "utf-8", **(extra_env or {})}
    return subprocess.run(
        [sys.executable, "-m", "atm.cli", "--dir", str(store), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=ROOT,
        timeout=120,
    )


@pytest.fixture()
def store(tmp_path):
    return tmp_path / ".atm"


def last_run_id(store: Path) -> str:
    return (store / "LAST").read_text(encoding="utf-8").strip()


def test_full_story_through_the_cli(store):
    rec = atm(store, "record", "--", "python", BOT)
    assert rec.returncode == 0, rec.stderr
    source = last_run_id(store)
    assert "completed" in rec.stdout

    rep = atm(store, "replay", source, "--times", "2")
    assert rep.returncode == 0, rep.stdout + rep.stderr
    assert rep.stdout.count("identical") == 2
    assert "Exact replay" in rep.stdout

    fork = atm(store, "fork", source, "--at", "2", "--tool-result", FIX, "--checks", CHECKS)
    assert fork.returncode == 0, fork.stdout + fork.stderr
    assert "FIRST DIVERGENCE" in fork.stdout
    assert "FAIL" in fork.stdout and "PASS" in fork.stdout
    fork_id = last_run_id(store)

    diff = atm(store, "diff", source, fork_id)
    assert diff.returncode == 0 and "First divergence: step 2" in diff.stdout

    check = atm(store, "check", source, fork_id, "--checks", CHECKS)
    assert check.returncode == 1  # the original fails, so the command signals failure
    assert "no false confidence" in check.stdout

    listing = atm(store, "list")
    assert listing.returncode == 0 and fork_id[-6:] in listing.stdout

    show = atm(store, "show", fork_id[-6:])
    assert show.returncode == 0 and "overridden" in show.stdout and "simulated" in show.stdout


def test_offline_demo_runs_the_whole_story(tmp_path):
    demo_store = tmp_path / ".atm-demo"
    r = atm(tmp_path / "unused", "demo", "--store", str(demo_store), "--repeats", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    for expected in ("FAIL", "identical", "FIRST DIVERGENCE", "PASS", "Root cause: step 2 (get_train_status)"):
        assert expected in r.stdout, expected
    assert "Traceback" not in r.stdout + r.stderr and "event loop cycle failed" not in r.stdout + r.stderr
    stats = atm(demo_store, "stats")
    assert stats.returncode == 0 and "saved" in stats.stdout
    assert "offline stand-in model" in " ".join(stats.stdout.split())  # its tokens are not billed Bedrock tokens


def test_offline_demo_second_story_blanket_run(tmp_path):
    r = atm(tmp_path / "unused", "demo", "--story", "blanket", "--store", str(tmp_path / ".atm-b"), "--repeats", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    for expected in ("stale", "identical", "simulated", "PASS", "Root cause: step 4 (get_dispatch_log)"):
        assert expected in r.stdout, expected
    assert "Traceback" not in r.stdout + r.stderr


def test_bisect_through_the_cli(store):
    assert atm(store, "record", "--", "python", BOT).returncode == 0
    source = last_run_id(store)
    r = atm(store, "bisect", source, "--checks", CHECKS, "--all", extra_env={"FOG_FEED": "recovered"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Root cause: step 2 (get_train_status)" in r.stdout
    assert r.stdout.count("data unchanged") >= 2  # steps 4 and 6 return identical data
    assert "Traceback" not in r.stdout + r.stderr


def test_cli_errors_are_friendly(store):
    assert atm(store, "record", "--", "python", BOT).returncode == 0
    source = last_run_id(store)

    r = atm(store, "fork", source, "--at", "2", "--tool-result", "missing.json")
    assert r.returncode == 2 and "File not found" in r.stdout

    r = atm(store, "fork", source, "--at", "1", "--tool-result", FIX)
    assert r.returncode == 2 and "needs a tool step" in r.stdout

    r = atm(store, "fork", source, "--at", "99", "--tool-result", FIX)
    assert r.returncode == 2 and "does not exist" in r.stdout

    r = atm(store, "fork", source, "--at", "2")
    assert r.returncode == 2 and "needs a change" in r.stdout

    r = atm(store, "check", source, "--checks", "nope.py")
    assert r.returncode == 2 and "not found" in r.stdout

    r = atm(store, "show", "run_nothing_like_this")
    assert r.returncode == 1 and "no run matches" in r.stdout

    for out in (r.stdout, r.stderr):
        assert "Traceback" not in out


def test_record_without_attach_explains_the_fix(store, tmp_path):
    script = tmp_path / "plain.py"
    script.write_text("print('an agent that forgot TimeMachine.attach')\n", encoding="utf-8")
    r = atm(store, "record", "--", "python", str(script))
    assert r.returncode == 1 and "TimeMachine.attach" in r.stdout


def test_check_all_rechecks_every_completed_run(tmp_path):
    demo_store = tmp_path / ".atm-demo"
    assert atm(tmp_path / "unused", "demo", "--store", str(demo_store), "--repeats", "1").returncode == 0
    r = atm(demo_store, "check", "--all", "--agent", "fog-mode", "--checks", CHECKS)
    assert r.returncode == 1, r.stdout + r.stderr  # the original run fails, as it should
    assert "Failing rules" in r.stdout and "no false confidence" in r.stdout
    replays = [json.loads(p.read_text())["verdict"]["passed"] for p in (demo_store / "runs").glob("*.json") if json.loads(p.read_text())["kind"] == "replay"]
    assert replays and all(v is False for v in replays)  # demo replays carry the same verdict as the original
