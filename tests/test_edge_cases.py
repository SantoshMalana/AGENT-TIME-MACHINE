"""Edge cases for the core engine: the situations real agents hit that the happy path does not."""

from __future__ import annotations

import pytest
from strands import Agent, tool
from strands.tools.executors import ConcurrentToolExecutor, SequentialToolExecutor

from atm import ForkSpec, RunStore, TimeMachine
from atm.diff import diff_runs
from examples.fog_mode import bot
from tests.fake_model import ScriptedModel
from tests.test_fork_diff import AFTER_FORK_SCRIPT, REAL_STATUS, fork_bot
from tests.test_record_replay import run_bot


@pytest.fixture()
def store(tmp_path):
    return RunStore(tmp_path / ".atm")


def machine_for(store, mode, *, source=None, fork=None, read_only=()):
    return TimeMachine(store, mode=mode, source_run=source, fork=fork, read_only=read_only, agent_name="edge")


# ---- several questions in one process ---------------------------------------------------------

TWO_QUESTIONS = [
    {"tools": [("get_train_status", {"train_number": "12056"})]},
    {"text": "First answer."},
    {"tools": [("find_next_train", {"from_station": "New Delhi", "to_station": "Patna", "after_time": "21:00"})]},
    {"text": "Second answer."},
]


def ask_twice(store, mode, source=None, questions=("Status of 12056?", "Next train to Patna?")):
    model = ScriptedModel(TWO_QUESTIONS if mode == "record" else [])
    agent = bot.build_agent(model=model)
    machine = machine_for(store, mode, source=source, read_only=bot.READ_ONLY_TOOLS)
    machine.install(agent)
    answers = []
    try:
        for q in questions:
            answers.append(str(agent(q)))
    finally:
        machine.finish()
    return machine.run, model, answers


def test_multiple_questions_in_one_run_record_and_replay(store):
    source, _, answers = ask_twice(store, "record")
    assert source["status"] == "completed"
    assert len(source["steps"]) == 6
    replay, model, replay_answers = ask_twice(store, "replay", source=source["runId"])
    assert model.calls == 0
    assert replay["status"] == "completed"
    assert replay_answers == answers
    assert diff_runs(source, replay).identical


def test_replay_that_stops_early_is_reported_as_diverged(store):
    source, _, _ = ask_twice(store, "record")
    replay, _, _ = ask_twice(store, "replay", source=source["runId"], questions=("Status of 12056?",))
    assert replay["status"] == "diverged"
    assert "recording has 6" in replay["divergence"]["reason"]


# ---- tools that fail ---------------------------------------------------------------------------


@tool
def flaky_lookup(code: str) -> dict:
    """Look up a code (always fails, like a timed-out API).

    Args:
        code: The code to look up.
    """
    raise TimeoutError("upstream API timed out")


def test_tool_exception_is_recorded_and_replayed_identically(store):
    script = [{"tools": [("flaky_lookup", {"code": "X1"})]}, {"text": "The lookup failed, sorry."}]

    def run(mode, source=None):
        model = ScriptedModel(script if mode == "record" else [])
        agent = Agent(model=model, tools=[flaky_lookup], callback_handler=None, tool_executor=SequentialToolExecutor())
        m = machine_for(store, mode, source=source, read_only=["flaky_lookup"])
        m.install(agent)
        try:
            out = str(agent("look up X1"))
        finally:
            m.finish()
        return m.run, model, out

    source, _, answer = run("record")
    tool_step = source["steps"][1]
    assert tool_step["status"] == "error"
    assert "timed out" in (tool_step["error"] or "")
    replay, model, replay_answer = run("replay", source["runId"])
    assert model.calls == 0 and replay_answer == answer
    assert diff_runs(source, replay).identical


# ---- safety rails ------------------------------------------------------------------------------


def test_concurrent_executor_is_switched_to_sequential(store):
    agent = Agent(model=ScriptedModel([]), tools=[bot.get_order] if hasattr(bot, "get_order") else [bot.get_train_status],
                  callback_handler=None, tool_executor=ConcurrentToolExecutor())
    machine_for(store, "record").install(agent)
    assert isinstance(agent.tool_executor, SequentialToolExecutor)


def test_replay_of_a_tool_result_fork_is_exact(store):
    source, _, _ = run_bot(store, "record")
    fork, _ = fork_bot(store, source["runId"], ForkSpec(at=2, tool_result=REAL_STATUS), AFTER_FORK_SCRIPT)
    replay, model, _ = run_bot(store, "replay", source=fork["runId"], script=[])
    assert model.calls == 0
    assert replay["status"] == "completed"
    assert diff_runs(fork, replay).identical


def test_fork_with_tool_result_and_new_prompt_together(store):
    source, _, _ = run_bot(store, "record")
    spec = ForkSpec(at=2, tool_result=REAL_STATUS, system_prompt=bot.SYSTEM_PROMPT + "\nBe brief.")
    fork, model = fork_bot(store, source["runId"], spec, AFTER_FORK_SCRIPT)
    assert fork["steps"][1]["origin"] == "overridden"
    assert model.calls == len(AFTER_FORK_SCRIPT)
    # the new prompt is in the recorded request of the first live model call
    first_live_model = next(s for s in fork["steps"] if s["type"] == "model" and s["n"] > 2)
    assert "Be brief." in store.get_blob(first_live_model["requestBlob"])["system_prompt"]


def test_fork_validation_errors(store):
    source, _, _ = run_bot(store, "record")
    with pytest.raises(ValueError, match="outside the source run"):
        TimeMachine(store, mode="fork", source_run=source["runId"], fork=ForkSpec(at=99, system_prompt="x"))
    with pytest.raises(ValueError, match="needs a change"):
        TimeMachine(store, mode="fork", source_run=source["runId"], fork=ForkSpec(at=1))
    with pytest.raises(ValueError, match="needs a source run"):
        TimeMachine(store, mode="replay")
    with pytest.raises(ValueError, match="unknown ATM mode"):
        TimeMachine(store, mode="rewind")


def test_overridden_tool_result_is_scrubbed_too(store):
    source, _, _ = run_bot(store, "record")
    leaky = {**REAL_STATUS, "contact": "ops@railways.example.com"}
    fork, _ = fork_bot(store, source["runId"], ForkSpec(at=2, tool_result=leaky), AFTER_FORK_SCRIPT)
    blob = store.get_blob(fork["steps"][1]["resultBlob"])
    assert "ops@railways.example.com" not in str(blob)
    assert "<email_1>" in str(blob)
