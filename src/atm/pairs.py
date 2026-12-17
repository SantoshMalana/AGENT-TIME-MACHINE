"""Every fix becomes training data: export preference pairs from forks that fixed a failure.

A fork that turns a failing run into a passing one holds a lesson for the model, but only some
forks hold a *preference* (same situation, better decision):

* a **prompt fork** (new system prompt, same data) works: up to some step the two runs saw the
  same conversation, then the original decided badly and the fork decided well. That step is a
  clean pair: context = the shared conversation under the ORIGINAL system prompt, chosen = the
  fork's decision, rejected = the original's. Training on it teaches the model to behave as if
  the rule were in its prompt.
* a **data fork** (new tool result) does not: the model saw different data, so its better answer
  is not a better decision in the same situation. Those are reported as skipped, with the reason.

Pairs are step-level and verified: both sides were checked by the same deterministic checks.
Formats: ``generic`` (prompt / chosen / rejected JSON) and ``nova`` (the bedrock-conversation-2024
preference format with candidates; tool calls are written out as text). AWS recommends on the
order of a thousand pairs for DPO, so this is a feed that grows with every bug you fix.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from .store import RunStore


def _without_ids(value: Any) -> Any:
    """toolUseIds are random per run; two conversations are the same if everything else is."""
    if isinstance(value, dict):
        return {k: _without_ids(v) for k, v in value.items() if k != "toolUseId"}
    if isinstance(value, list):
        return [_without_ids(v) for v in value]
    return value


def _situation(messages: Any) -> Any:
    """What the model knew: every user and tool message, and the actions it took so far.

    The model's own earlier wording is left out (it differs on every live run); its tool calls
    and everything it was told must match for two contexts to count as the same situation.
    """
    out = []
    for m in messages or []:
        content = m.get("content") or []
        if m.get("role") == "assistant":
            content = [b for b in content if "toolUse" in b]
        out.append({"role": m.get("role"), "content": _without_ids(content)})
    return out


def _system_text(system: Any) -> str:
    if isinstance(system, str):
        return system
    if isinstance(system, list):
        return "\n".join(b.get("text", "") for b in system if isinstance(b, dict))
    return ""


def _model_steps(run: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {s["n"]: s for s in run.get("steps", []) if s["type"] == "model"}


def _passed(run: dict[str, Any]) -> bool | None:
    return (run.get("verdict") or {}).get("passed")


def find_pair(store: RunStore, original: dict[str, Any], fork: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """The first model step where the same conversation led to different decisions."""
    at = fork.get("forkStep") or (fork.get("fork") or {}).get("at") or 1
    a_steps, b_steps = _model_steps(original), _model_steps(fork)
    for n in sorted(set(a_steps) & set(b_steps)):
        if n < at:
            continue
        a, b = a_steps[n], b_steps[n]
        req_a, req_b = store.get_blob(a["requestBlob"]), store.get_blob(b["requestBlob"])
        if _situation(req_a.get("messages")) != _situation(req_b.get("messages")):
            return None, (
                f"at step {n} the fork's model saw different data than the original, so a better answer there is "
                "a better outcome, not a better decision (a data fork proves a fix; it is not a preference pair)"
            )
        if a["signature"] == b["signature"]:
            continue  # same decision (maybe different wording); keep walking
        resp_a, resp_b = store.get_blob(a["responseBlob"]), store.get_blob(b["responseBlob"])
        return {
            "id": f"{original['runId']}~{fork['runId']}@{n}",
            "step": n,
            "system": _system_text(req_a.get("system_prompt")),  # the ORIGINAL prompt: learn to need no rule
            "messages": copy.deepcopy(req_a.get("messages") or []),
            "chosen": resp_b.get("message"),
            "rejected": resp_a.get("message"),
            "meta": {
                "originalRun": original["runId"],
                "fixedRun": fork["runId"],
                "forkStep": at,
                "chosenDecision": b["signature"],
                "rejectedDecision": a["signature"],
                "checks": {
                    "chosen": [c["name"] for c in (fork.get("verdict") or {}).get("checks", []) if c.get("passed")],
                    "rejectedFailed": [c["name"] for c in (original.get("verdict") or {}).get("checks", []) if c.get("passed") is False],
                },
            },
        }, "ok"
    return None, "the fork made the same decisions as the original at every shared step"


def collect_pairs(store: RunStore, only: list[str] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    runs = {r["runId"]: r for r in store.list_runs()}
    wanted = {store.resolve(ref) for ref in only} if only else None
    pairs, skipped = [], []
    for run in runs.values():
        if run.get("kind") != "fork" or (run.get("purpose") or "").startswith("bisect"):
            continue
        if wanted is not None and run["runId"] not in wanted:
            continue
        original = runs.get(run.get("parentRunId") or "")
        reason = None
        if original is None:
            reason = "the original run is not in this store"
        elif _passed(run) is not True:
            reason = "the fork does not pass its checks (run `atm check` on it first)" if _passed(run) is None else "the fork does not pass its checks"
        elif _passed(original) is not False:
            reason = "the original does not fail its checks (run `atm check` on it first)" if _passed(original) is None else "the original passes too"
        if reason is None:
            pair, reason = find_pair(store, original, run)
            if pair:
                pairs.append(pair)
                continue
        skipped.append({"fork": run["runId"], "reason": reason})
    return pairs, skipped


# ---- formats ------------------------------------------------------------------------------


def _block_text(block: dict[str, Any]) -> str:
    if "text" in block:
        return block["text"]
    if "toolUse" in block:
        use = block["toolUse"]
        return f"[calls {use.get('name')}({json.dumps(use.get('input') or {}, ensure_ascii=False)})]"
    if "toolResult" in block:
        res = block["toolResult"]
        parts = []
        for c in res.get("content") or []:
            parts.append(c["text"] if "text" in c else json.dumps(c.get("json"), ensure_ascii=False))
        return f"[tool result ({res.get('status', 'success')}): {' '.join(parts)}]"
    return json.dumps(block, ensure_ascii=False)


def _as_text(message: dict[str, Any] | None) -> str:
    return "\n".join(_block_text(b) for b in (message or {}).get("content") or []).strip()


def to_generic(pair: dict[str, Any]) -> dict[str, Any]:
    return {
        "prompt": {"system": pair["system"], "messages": pair["messages"]},
        "chosen": pair["chosen"],
        "rejected": pair["rejected"],
        "meta": {"id": pair["id"], "step": pair["step"], **pair["meta"]},
    }


def to_nova(pair: dict[str, Any]) -> dict[str, Any]:
    """bedrock-conversation-2024 preference record: the last turn holds the two candidates."""
    messages = [
        {"role": m.get("role"), "content": [{"text": _as_text(m) or "(empty)"}]} for m in pair["messages"]
    ]
    messages.append(
        {
            "role": "assistant",
            "candidates": [
                {"content": [{"text": _as_text(pair["chosen"])}], "preferenceLabel": "preferred"},
                {"content": [{"text": _as_text(pair["rejected"])}], "preferenceLabel": "non-preferred"},
            ],
        }
    )
    return {"schemaVersion": "bedrock-conversation-2024", "system": [{"text": pair["system"]}], "messages": messages}


FORMATS = {"generic": to_generic, "nova": to_nova}
