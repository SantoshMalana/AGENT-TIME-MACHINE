"""Regression test exported by `atm export-test` from run run_20261217-051110_717f8f.

A fork at step 2 of run_20261217-050641_dd3c24: the fix this test keeps fixed.
It replays the recording against today's agent code with no model calls and no credentials,
then re-runs the checks. It fails if the agent's behaviour changes (the replay diverges at a
named step) or if the checks stop giving the expected result (checks PASS).
"""

from pathlib import Path

from atm.testing import replay_and_check

FIXTURE = Path(__file__).parent / "fixtures" / "bedrock_fixed_by_real_status"


def test_bedrock_fixed_by_real_status():
    replay_and_check(
        FIXTURE,
        "run_20261217-051110_717f8f",
        agent="atm.demo.fog:build_agent",
        checks=FIXTURE / "checks.py",
        expect_pass=True,
    )
