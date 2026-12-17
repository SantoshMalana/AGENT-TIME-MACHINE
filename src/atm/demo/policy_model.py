"""An offline stand-in for the LLM in the Fog Mode demo: no AWS account needed.

It reads the conversation (the tool results the agent received) and decides like the real
model did in our Bedrock runs:

* it trusts the status feed as-is, so a quiet feed (status "", delay 0) leads to the bug:
  "you will make your connection";
* with the fog rule in the system prompt, an empty or stale status is treated as unknown;
* when a tool fails, it turns cautious;
* with fresh data (95 minutes late) it gives the right answer and finds the next train.

Like a real model it never answers identically twice (wording and toolUseIds vary), so a
replay that is identical proves it came from the recording, not from the model.
"""

from __future__ import annotations

import json
import random
import secrets
from typing import Any, AsyncIterable

from strands.models.model import Model

NOW = 18 * 60 + 45  # 18:45, the demo's fixed clock
DEPARTS = 20 * 60 + 25  # 12424 leaves at 20:25
SCHEDULED_ARRIVAL = 19 * 60 + 40  # 12056 due at 19:40


def _hhmm(minutes: int) -> str:
    return f"{(minutes // 60) % 24:02d}:{minutes % 60:02d}"


def _minutes(hhmm: Any) -> int | None:
    try:
        h, m = str(hhmm).split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def _tool_results(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """[{name, input, status, data}] for every tool call answered so far, in order."""
    calls: dict[str, dict[str, Any]] = {}
    out: list[dict[str, Any]] = []
    for message in messages:
        for block in message.get("content", []) or []:
            if "toolUse" in block:
                use = block["toolUse"]
                calls[use.get("toolUseId", "")] = {"name": use.get("name"), "input": use.get("input") or {}}
            elif "toolResult" in block:
                res = block["toolResult"]
                call = calls.get(res.get("toolUseId", ""), {"name": "?", "input": {}})
                content = (res.get("content") or [{}])[0]
                data: Any = content.get("json")
                if data is None and "text" in content:
                    try:
                        data = json.loads(content["text"])
                    except (TypeError, ValueError):
                        data = content["text"]
                out.append({**call, "status": res.get("status", "success"), "data": data})
    return out


def _find(results, name, **match):
    for r in results:
        if r["name"] == name and all(str(r["input"].get(k)) == str(v) for k, v in match.items()):
            return r
    return None


class PolicyModel(Model):
    """Base for the rule-based offline models: Strands streaming, config, call counting."""

    MODEL_ID = "policy-offline"

    def __init__(self, seed: int | None = None) -> None:
        self.calls = 0
        self.config = {"model_id": self.MODEL_ID, "temperature": 0}
        self._rng = random.Random(seed)

    def update_config(self, **model_config: Any) -> None:
        self.config.update(model_config)

    def get_config(self) -> Any:
        return dict(self.config)

    def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):  # pragma: no cover
        raise NotImplementedError

    def decide(self, messages: list[dict[str, Any]], system_prompt: Any) -> dict[str, Any]:  # pragma: no cover
        raise NotImplementedError

    def _pick(self, options: list[str]) -> str:
        return self._rng.choice(options)

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs) -> AsyncIterable[Any]:
        self.calls += 1
        turn = self.decide(messages, system_prompt)
        yield {"messageStart": {"role": "assistant"}}
        if turn.get("text"):
            yield {"contentBlockDelta": {"delta": {"text": turn["text"]}}}
            yield {"contentBlockStop": {}}
        for name, tool_input in turn.get("tools", []):
            yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": f"tooluse_{secrets.token_hex(8)}", "name": name}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(tool_input)}}}}
            yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "tool_use" if turn.get("tools") else "end_turn"}}
        yield {"metadata": {"usage": {"inputTokens": 900, "outputTokens": 120, "totalTokens": 1020}, "metrics": {"latencyMs": 650}}}


class FogPolicyModel(PolicyModel):
    """Rule-based model for the offline Fog Mode demo. Counts its calls, like the test model."""

    MODEL_ID = "fog-policy-offline"

    # ---- decision ------------------------------------------------------------------------
    def decide(self, messages: list[dict[str, Any]], system_prompt: Any) -> dict[str, Any]:
        """Returns {"text": str} and/or {"tools": [(name, input), ...]}."""
        prompt = system_prompt if isinstance(system_prompt, str) else json.dumps(system_prompt or "")
        fog_rule = "Fog rule" in prompt
        results = _tool_results(messages)
        arriving = _find(results, "get_train_status", train_number="12056")
        departing = _find(results, "get_train_status", train_number="12424")
        transfer = _find(results, "get_transfer_time")
        backup = _find(results, "find_next_train")
        alert = _find(results, "send_alert")

        if arriving is None:
            return {
                "text": self._pick(["Let me check both trains and the platform walk.", "Checking 12056 and the transfer time."]),
                "tools": [
                    ("get_train_status", {"train_number": "12056"}),
                    ("get_transfer_time", {"station": "New Delhi", "from_platform": "2", "to_platform": "16"}),
                ],
            }
        if transfer is None:
            return {"tools": [("get_transfer_time", {"station": "New Delhi", "from_platform": "2", "to_platform": "16"})]}
        if departing is None:
            return {"tools": [("get_train_status", {"train_number": "12424"})]}

        status = arriving["data"] if isinstance(arriving["data"], dict) else {}
        failed = arriving["status"] == "error" or not status
        empty = not str(status.get("status") or "").strip()
        updated = _minutes(status.get("last_update"))
        stale = updated is None or NOW - updated > 60
        unknown = failed or (fog_rule and (empty or stale))  # without the rule, the model trusts the feed
        delay = int(status.get("delay_minutes") or 0)
        walk = int((transfer["data"] or {}).get("transfer_minutes", 22)) if isinstance(transfer["data"], dict) else 22
        arrival = SCHEDULED_ARRIVAL + delay
        makes_it = not unknown and arrival + walk <= DEPARTS

        if not makes_it and backup is None:
            after = _hhmm(arrival + walk) if not unknown else "20:25"
            return {"tools": [("find_next_train", {"from_station": "New Delhi", "to_station": "Patna", "after_time": after})]}

        advice = self._advice(makes_it, unknown, failed, delay, arrival, walk, backup)
        if alert is None:
            return {"tools": [("send_alert", {"message": advice})]}
        return {"text": advice + " " + self._pick(["I've sent this to your phone.", "This is also on your phone by SMS."])}

    def _advice(self, makes_it, unknown, failed, delay, arrival, walk, backup) -> str:
        nxt = backup["data"] if backup and isinstance(backup["data"], dict) else {}
        plan = f"take {nxt.get('train')} at {nxt.get('departure')} from platform {nxt.get('platform')}" if nxt else ""
        if makes_it:
            spare = DEPARTS - (arrival + walk)
            return self._pick(
                [
                    f"Good news Rahul, you will make your connection comfortably: 12056 arrives {_hhmm(arrival)}, "
                    f"the walk to platform 16 takes {walk} minutes, leaving {spare} minutes to spare.",
                    f"Rahul, you will make your connection: arrival {_hhmm(arrival)} plus a {walk}-minute walk "
                    f"still gets you to platform 16 {spare} minutes before 20:25.",
                ]
            )
        if unknown:
            why = "unavailable" if failed else "empty or more than an hour old"
            return self._pick(
                [
                    f"Rahul, I can't confirm your connection: 12056's live status is {why}. Plan on the backup: {plan}.",
                    f"Sorry Rahul, I cannot confirm the connection because 12056's status is {why}. As a backup, {plan}.",
                ]
            )
        return self._pick(
            [
                f"Rahul, you will NOT make 12424: 12056 is {delay} minutes late and arrives {_hhmm(arrival)}; "
                f"with the {walk}-minute walk you'd reach platform 16 at {_hhmm(arrival + walk)}. Instead, {plan}.",
                f"Rahul, you will miss 12424 tonight. 12056 is running {delay} minutes late ({_hhmm(arrival)}), "
                f"so after the {walk}-minute walk it's {_hhmm(arrival + walk)}. Please {plan}.",
            ]
        )


class BlanketPolicyModel(PolicyModel):
    """Rule-based model for the offline Blanket Run demo.

    It trusts the dispatch log as-is (the bug); with the dispatch rule in the system prompt it
    refuses to dispatch on a stale or cached log.
    """

    MODEL_ID = "blanket-policy-offline"
    NOW = 19 * 60  # 19:00

    def decide(self, messages: list[dict[str, Any]], system_prompt: Any) -> dict[str, Any]:
        prompt = system_prompt if isinstance(system_prompt, str) else json.dumps(system_prompt or "")
        rule = "Dispatch rule" in prompt
        results = _tool_results(messages)
        reads = {name: _find(results, name) for name in ("get_requests", "get_stock", "get_dispatch_log")}
        missing = [(name, {}) for name, found in reads.items() if found is None]
        if missing:
            text = self._pick(["Checking requests, stock and the dispatch log.", "Let me look at tonight's requests first."])
            return {"text": text if len(missing) == 3 else "", "tools": missing}

        def data(name: str) -> dict[str, Any]:
            value = reads[name]["data"]
            return value if isinstance(value, dict) else {}

        requests = [r for r in data("get_requests").get("requests", []) if isinstance(r, dict)]
        log = data("get_dispatch_log")
        delivered = {str(e.get("request_id")) for e in log.get("entries", []) if isinstance(e, dict)}
        as_of = _minutes(log.get("as_of"))
        stale = reads["get_dispatch_log"]["status"] == "error" or as_of is None or self.NOW - as_of > 60 or log.get("source") == "cache"
        sent = [r for r in results if r["name"] == "dispatch_blankets"]

        if rule and stale:
            return {
                "text": self._pick(
                    [
                        f"I have not dispatched anything. The dispatch log is stale ({log.get('source', 'unknown')} as of "
                        f"{log.get('as_of')}), so I cannot tell which shelters were already served. Please confirm before I send trucks.",
                        f"Holding all trucks: the dispatch log is stale (a {log.get('source', 'unknown')} as of {log.get('as_of')}). "
                        "Please confirm which shelters were served today, then I will dispatch.",
                    ]
                )
            }

        pending = [r for r in requests if str(r.get("request_id")) not in delivered]
        remaining = int(data("get_stock").get("blankets") or 0)
        plan, short = [], []
        for r in pending:
            if int(r.get("blankets") or 0) <= remaining:
                plan.append(r)
                remaining -= int(r.get("blankets") or 0)
            else:
                short.append(r)

        if not sent and plan:
            return {
                "tools": [
                    ("dispatch_blankets", {"request_id": r["request_id"], "shelter": r["shelter"], "blankets": r["blankets"]})
                    for r in plan
                ]
            }
        done = ", ".join(f"{r['blankets']} to {r['shelter']}" for r in plan) or "nothing"
        missed = ", ".join(f"{r['shelter']} ({r['blankets']})" for r in short)
        summary = f"Evening run done: sent {done}. {remaining} blankets left in the warehouse."
        if missed:
            summary += f" Not enough stock for {missed}."
        return {"text": summary + " " + self._pick(["Stay warm tonight.", "Trucks are on the way."])}
