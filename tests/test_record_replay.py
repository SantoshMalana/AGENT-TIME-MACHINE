"""Day 1 gate: record once, replay three times identically with zero live model calls."""

from __future__ import annotations

import pytest

from atm import ForkSpec, ReplayDivergence, RunStore, TimeMachine
from examples.fog_mode import bot
from tests.fake_model import ScriptedModel

QUESTION = bot.DEFAULT_QUESTION

# What a model might do for Rahul's question: check both trains, check the transfer,
# answer, then (stop reason tool_use) send the SMS, then finish.
SCRIPT = [
    {"text": "Let me check both trains.", "tools": [("get_train_status", {"train_number": "12056"})]},
    {"tools": [("get_train_status", {"train_number": "12424"})]},
    {"tools": [("get_transfer_time", {"station": "New Delhi", "from_platform": "2", "to_platform": "16"})]},
    {"tools": [("send_alert", {"message": "You will make 12424 at 20:25."})]},
    {"text": "Good news Rahul, you will make your connection."},
]


def run_bot(store: RunStore, mode: str, *, source: str | None = None, fork: ForkSpec | None = None, script=SCRIPT):
    model = ScriptedModel(script)
    agent = bot.build_agent(model=model)
    machine = TimeMachine(
        store,
        mode=mode,
        source_run=source,
        fork=fork,
        read_only=bot.READ_ONLY_TOOLS,
        agent_name="fog-mode",
        command=["python", "examples/fog_mode/bot.py"],
    )
    machine.install(agent)
    try:
        result = agent(QUESTION)
    finally:
        machine.finish()
    return machine.run, model, str(result)


@pytest.fixture()
def store(tmp_path):
    return RunStore(tmp_path / ".atm")


def test_record_writes_every_step(store):
    run, model, _ = run_bot(store, "record")
    assert run["status"] == "completed"
    assert model.calls == 5
    types = [s["type"] for s in run["steps"]]
    assert types == ["model", "tool", "model", "tool", "model", "tool", "model", "tool", "model"]
    assert [s["n"] for s in run["steps"]] == list(range(1, 10))
    tool_steps = [s for s in run["steps"] if s["type"] == "tool"]
    assert all(s["parentStep"] == s["n"] - 1 for s in tool_steps)
    assert {s["name"]: s["effectClass"] for s in tool_steps}["send_alert"] == "effect"
    assert run["input"] == QUESTION
    assert "you will make your connection" in run["finalAnswer"]


def test_replay_three_times_identical_with_zero_model_calls(store, capsys):
    source, _, original_answer = run_bot(store, "record")
    capsys.readouterr()
    for _ in range(3):
        replay, model, answer = run_bot(store, "replay", source=source["runId"])
        assert model.calls == 0, "replay must never call the model"
        assert replay["status"] == "completed"
        assert answer == original_answer
        assert [s["signature"] for s in replay["steps"]] == [s["signature"] for s in source["steps"]]
        assert [s.get("resultBlob") or s.get("responseBlob") for s in replay["steps"]] == [
            s.get("resultBlob") or s.get("responseBlob") for s in source["steps"]
        ]
        assert all(s["origin"] == "replayed" for s in replay["steps"])
    # The SMS tool is a side effect: it must not have run again during replays.
    assert "[SMS SENT" not in capsys.readouterr().out


def test_replay_detects_changed_prompt(store):
    source, _, _ = run_bot(store, "record")
    model = ScriptedModel(SCRIPT)
    agent = bot.build_agent(model=model, system_prompt=bot.SYSTEM_PROMPT + "\nBe brief.")
    machine = TimeMachine(store, mode="replay", source_run=source["runId"], read_only=bot.READ_ONLY_TOOLS)
    machine.install(agent)
    with pytest.raises(ReplayDivergence) as err:
        agent(QUESTION)
    assert err.value.step == 1
    assert machine.run["status"] == "diverged"
    assert model.calls == 0


def test_runs_survive_json_round_trip(store):
    source, _, _ = run_bot(store, "record")
    loaded = store.load_run(source["runId"])
    assert loaded["steps"] == source["steps"]
    assert store.load_run("last")["runId"] == source["runId"]
