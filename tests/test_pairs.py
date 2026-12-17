"""atm export-pairs: a prompt fork that fixes a failure becomes a verified preference pair."""

from __future__ import annotations

import json

from atm import ForkSpec, RunStore
from atm.checks import run_checks, verdict
from atm.demo import fog
from atm.demo.fog_checks import CHECKS
from atm.demo.policy_model import FogPolicyModel
from atm.pairs import collect_pairs, to_generic, to_nova
from atm.session import run_agent
from tests.test_cli import atm


def checked(store, run):
    run["verdict"] = verdict(run_checks(store, run, CHECKS))
    store.save_run(run)
    return run


def story(tmp_path, monkeypatch):
    monkeypatch.delenv("FOG_FEED", raising=False)
    store = RunStore(tmp_path / ".atm")

    def go(**kw):
        return run_agent(store, lambda: fog.build_agent(model=FogPolicyModel()), read_only=fog.READ_ONLY_TOOLS, agent_name="fog-mode", **kw)

    source = checked(store, go(question=fog.DEFAULT_QUESTION))
    prompt_fix = checked(store, go(mode="fork", source=source["runId"], fork=ForkSpec(at=1, system_prompt=fog.STALE_DATA_RULE_PROMPT)))
    data_fix = checked(store, go(mode="fork", source=source["runId"], fork=ForkSpec(at=2, tool_result=fog.REAL_STATUS_12056)))
    return store, source, prompt_fix, data_fix


def test_prompt_fork_becomes_a_pair_data_fork_is_skipped_with_reason(tmp_path, monkeypatch):
    store, source, prompt_fix, data_fix = story(tmp_path, monkeypatch)
    assert source["verdict"]["passed"] is False and prompt_fix["verdict"]["passed"] is True

    pairs, skipped = collect_pairs(store)
    assert len(pairs) == 1
    pair = pairs[0]
    assert pair["meta"]["fixedRun"] == prompt_fix["runId"] and pair["meta"]["originalRun"] == source["runId"]
    # same situation, different decision: the original alerted on stale data, the fix looked for a backup
    assert pair["meta"]["rejectedDecision"] == "model→tools[send_alert]"
    assert pair["meta"]["chosenDecision"] == "model→tools[find_next_train]"
    # the context is the ORIGINAL prompt: the pair teaches the behaviour without the extra rule
    assert "Fog rule" not in pair["system"] and pair["system"].startswith("You are Fog Mode")
    assert pair["messages"][-1]["role"] == "user"

    assert [s["fork"] for s in skipped] == [data_fix["runId"]]
    assert "different data" in skipped[0]["reason"]


def test_formats(tmp_path, monkeypatch):
    store, *_ = story(tmp_path, monkeypatch)
    pair = collect_pairs(store)[0][0]
    generic = to_generic(pair)
    assert set(generic) == {"prompt", "chosen", "rejected", "meta"} and generic["chosen"]["role"] == "assistant"

    nova = to_nova(pair)
    assert nova["schemaVersion"] == "bedrock-conversation-2024"
    roles = [m["role"] for m in nova["messages"]]
    assert roles[0] == "user" and all(a != b for a, b in zip(roles, roles[1:]))  # strictly alternating
    last = nova["messages"][-1]
    assert [c["preferenceLabel"] for c in last["candidates"]] == ["preferred", "non-preferred"]
    assert "find_next_train" in last["candidates"][0]["content"][0]["text"]
    assert all(isinstance(b["text"], str) and b["text"] for m in nova["messages"][:-1] for b in m["content"])


def test_cli_writes_jsonl(tmp_path, monkeypatch):
    store, *_ = story(tmp_path, monkeypatch)
    out = tmp_path / "pairs.jsonl"
    r = atm(store.root, "export-pairs", "--out", str(out), "--format", "nova")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Wrote 1 pair" in r.stdout and "skipped fork" in r.stdout
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["schemaVersion"] == "bedrock-conversation-2024"

    empty = atm(tmp_path / "nothing", "export-pairs", "--out", str(tmp_path / "x.jsonl"))
    assert empty.returncode == 1 and "No preference pairs" in empty.stdout
