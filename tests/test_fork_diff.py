"""Fork: rewind to a step, change one thing, go live from there. Diff: find where runs split."""

from __future__ import annotations

import json

import pytest

from atm import ForkSpec, RunStore, TimeMachine
from atm.diff import CHANGED, SAME, diff_runs
from examples.fog_mode import bot
from tests.fake_model import ScriptedModel
from tests.test_record_replay import SCRIPT, run_bot

REAL_STATUS = {"train": "12056", "status": "running late in dense fog", "delay_minutes": 95, "last_update": "18:41"}

# After the fork at step 2 the model is live again from step 3: it sees the real delay,
# looks up the next train, warns Rahul by SMS, and answers.
AFTER_FORK_SCRIPT = [
    {"tools": [("find_next_train", {"from_station": "New Delhi", "to_station": "Patna", "after_time": "21:15"})]},
    {"tools": [("send_alert", {"message": "12056 is 95 min late. Take 12394 at 22:40."})]},
    {"text": "Rahul, you will miss 12424. Take 12394 at 22:40 from platform 12."},
]


@pytest.fixture()
def store(tmp_path):
    return RunStore(tmp_path / ".atm")


def fork_bot(store, source_id, fork: ForkSpec, script, system_prompt=bot.SYSTEM_PROMPT):
    model = ScriptedModel(script)
    agent = bot.build_agent(model=model, system_prompt=system_prompt)
    machine = TimeMachine(store, mode="fork", source_run=source_id, fork=fork, read_only=bot.READ_ONLY_TOOLS)
    machine.install(agent)
    try:
        agent(bot.DEFAULT_QUESTION)
    finally:
        machine.finish()
    return machine.run, model


def test_fork_at_tool_step_replays_prefix_and_goes_live(store, capsys):
    source, _, _ = run_bot(store, "record")
    capsys.readouterr()
    fork, model = fork_bot(store, source["runId"], ForkSpec(at=2, tool_result=REAL_STATUS), AFTER_FORK_SCRIPT)

    origins = [(s["n"], s["origin"]) for s in fork["steps"]]
    assert origins[0] == (1, "replayed")  # model step 1 from the recording, no model call
    assert origins[1] == (2, "overridden")  # the tool result we changed
    assert model.calls == len(AFTER_FORK_SCRIPT)  # everything after step 2 was live
    assert fork["parentRunId"] == source["runId"] and fork["forkStep"] == 2
    assert "miss 12424" in fork["finalAnswer"]

    # The overridden result is what the model saw.
    step2 = fork["steps"][1]
    result = store.get_blob(step2["resultBlob"])
    assert "95" in json.dumps(result)

    # send_alert is a side effect: simulated in a fork, never really sent.
    alert = next(s for s in fork["steps"] if s["type"] == "tool" and s["name"] == "send_alert")
    assert alert["origin"] == "simulated"
    assert "[SMS SENT" not in capsys.readouterr().out


def test_diff_marks_the_fork_step_as_first_divergence(store):
    source, _, _ = run_bot(store, "record")
    fork, _ = fork_bot(store, source["runId"], ForkSpec(at=2, tool_result=REAL_STATUS), AFTER_FORK_SCRIPT)
    result = diff_runs(source, fork)
    assert result.rows[0].kind == SAME
    first = result.first_divergence
    assert first.kind == CHANGED and first.b["n"] == 2
    assert first.note == "tool result replaced by the fork"
    summary = result.summary()
    assert summary["firstDivergence"] == 2
    assert summary["sameFinalAnswer"] is False
    assert summary["sameToolOrder"] is False


def test_diff_of_a_replay_is_identical(store):
    source, _, _ = run_bot(store, "record")
    replay, _, _ = run_bot(store, "replay", source=source["runId"])
    assert diff_runs(source, replay).identical


def test_fork_with_new_system_prompt_from_a_model_step(store):
    source, _, _ = run_bot(store, "record")
    final_model_step = max(s["n"] for s in source["steps"] if s["type"] == "model")
    new_prompt = bot.SYSTEM_PROMPT + "\nFog rule: never treat a stale status as on time."
    script = [{"text": "Rahul, I cannot confirm 12056's arrival; the status is 3 hours old. Backup: 12394 at 22:40."}]
    fork, model = fork_bot(store, source["runId"], ForkSpec(at=final_model_step, system_prompt=new_prompt), script)
    assert model.calls == 1
    assert all(s["origin"] == "replayed" for s in fork["steps"] if s["n"] < final_model_step)
    assert "cannot confirm" in fork["finalAnswer"]
    # Replaying the fork re-applies its prompt change, so it is exact too.
    replay = run_bot(store, "replay", source=fork["runId"], script=[])[0]
    assert replay["status"] == "completed"
    assert diff_runs(fork, replay).identical


def test_fork_rejects_tool_result_on_a_model_step(store):
    source, _, _ = run_bot(store, "record")
    with pytest.raises(ValueError, match="needs a tool step"):
        TimeMachine(store, mode="fork", source_run=source["runId"], fork=ForkSpec(at=1, tool_result={"x": 1}))


def test_diff_names_a_changed_final_answer():
    from atm.diff import _note_for_change

    a = {"type": "model", "signature": "model→answer"}
    assert _note_for_change(a, dict(a)) == "different final answer"
    b = {"type": "model", "signature": "model→tools[get_train_status]"}
    assert _note_for_change(b, dict(b)) == "same decision, different wording"
