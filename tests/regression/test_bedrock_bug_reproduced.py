"""Regression test exported by `atm export-test` from run run_20261217-050641_dd3c24.

An original recording.
It replays the recording against today's agent code with no model calls and no credentials,
then re-runs the checks. It fails if the agent's behaviour changes (the replay diverges at a
named step) or if the checks stop giving the expected result (checks FAIL, the bug is reproduced).
"""

from pathlib import Path

from atm.testing import replay_and_check

FIXTURE = Path(__file__).parent / "fixtures" / "bedrock_bug_reproduced"


def test_bedrock_bug_reproduced():
    replay_and_check(
        FIXTURE,
        "run_20261217-050641_dd3c24",
        agent="atm.demo.fog:build_agent",
        checks=FIXTURE / "checks.py",
        expect_pass=False,
    )
