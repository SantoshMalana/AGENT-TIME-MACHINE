"""A scripted Strands model for offline tests.

It behaves like a real LLM where it matters for replay: every live call produces fresh
random toolUseIds and slightly different wording, so a replay that matched by text or by
toolUseId from a *new* call would fail. It counts live calls so tests can prove replay made 0.
"""

from __future__ import annotations

import json
import secrets
from typing import Any, AsyncIterable

from strands.models.model import Model


class ScriptedModel(Model):
    def __init__(self, script: list[dict[str, Any]], model_id: str = "scripted-test-model") -> None:
        """script: one entry per model call: {"text": str} and/or {"tools": [(name, input), ...]}."""
        self.script = script
        self.calls = 0
        self.config = {"model_id": model_id, "temperature": 0}

    def update_config(self, **model_config: Any) -> None:
        self.config.update(model_config)

    def get_config(self) -> Any:
        return dict(self.config)

    def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):  # pragma: no cover
        raise NotImplementedError

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs) -> AsyncIterable[Any]:
        if self.calls >= len(self.script):
            raise RuntimeError(f"ScriptedModel ran out of script after {self.calls} calls")
        turn = self.script[self.calls]
        self.calls += 1
        noise = secrets.token_hex(2)  # live wording differs every call, like a real model

        yield {"messageStart": {"role": "assistant"}}
        if turn.get("text"):
            yield {"contentBlockDelta": {"delta": {"text": f"{turn['text']} [{noise}]"}}}
            yield {"contentBlockStop": {}}
        for name, tool_input in turn.get("tools", []):
            tool_use_id = f"tooluse_{secrets.token_hex(6)}"
            yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": tool_use_id, "name": name}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(tool_input)}}}}
            yield {"contentBlockStop": {}}
        stop = "tool_use" if turn.get("tools") else "end_turn"
        yield {"messageStop": {"stopReason": stop}}
        yield {
            "metadata": {
                "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
                "metrics": {"latencyMs": 7},
            }
        }
