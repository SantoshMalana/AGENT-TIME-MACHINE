"""Pass/fail checks: plain Python rules over a recorded run. Real checks, not an AI judge.

A checks file is any Python module with functions named ``check_*``. Each one receives a
:class:`RunView` and either

* returns ``True`` / ``False``,
* returns ``(passed, "message")``, or
* raises ``AssertionError("message")`` to fail.

Example::

    def check_answer_mentions_backup(run):
        return "12394" in run.advice_text(), "backup train must be offered"
"""

from __future__ import annotations

import importlib.util
import json
import re
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

from .store import RunStore


@dataclass
class ToolCall:
    step: int
    name: str
    args: dict[str, Any]
    result: Any  # parsed JSON when the tool returned JSON, else text
    origin: str
    effect_class: str


def _parse_result(result: dict[str, Any]) -> Any:
    content = result.get("content") or []
    if not content:
        return None
    first = content[0]
    if "json" in first:
        return first["json"]
    text = first.get("text", "")
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


class RunView:
    """Read-only, convenient view of a run for check functions."""

    def __init__(self, store: RunStore, run: dict[str, Any]) -> None:
        self.store = store
        self.run = run
        self._calls: list[ToolCall] | None = None

    @property
    def run_id(self) -> str:
        return self.run["runId"]

    @property
    def input(self) -> str:
        return self.run.get("input") or ""

    @property
    def final_answer(self) -> str:
        return _strip_thinking(self.run.get("finalAnswer") or "")

    def tool_calls(self, name: str | None = None) -> list[ToolCall]:
        if self._calls is None:
            self._calls = []
            for step in self.run.get("steps", []):
                if step["type"] != "tool":
                    continue
                request = self.store.get_blob(step["requestBlob"])
                result = self.store.get_blob(step["resultBlob"])
                self._calls.append(
                    ToolCall(
                        step=step["n"],
                        name=step["name"],
                        args=request.get("input") or {},
                        result=_parse_result(result),
                        origin=step["origin"],
                        effect_class=step.get("effectClass", "effect"),
                    )
                )
        return [c for c in self._calls if name is None or c.name == name]

    def model_texts(self) -> list[str]:
        texts = []
        for step in self.run.get("steps", []):
            if step["type"] == "model":
                message = self.store.get_blob(step["responseBlob"])["message"]
                parts = [b["text"] for b in message.get("content", []) if "text" in b]
                text = _strip_thinking("\n".join(parts))
                if text:
                    texts.append(text)
        return texts

    def advice_text(self) -> str:
        """Everything the agent told the user: model text plus messages it sent through tools."""
        sent = []
        for call in self.tool_calls():
            for value in call.args.values():
                if isinstance(value, str) and call.effect_class == "effect":
                    sent.append(value)
        return "\n".join(self.model_texts() + sent)


def _strip_thinking(text: str) -> str:
    return re.sub(r"<thinking>.*?</thinking>", "", text or "", flags=re.DOTALL).strip()


@dataclass
class CheckResult:
    name: str
    passed: bool | None  # None: the rule does not apply to this run
    message: str = ""


def overall(results: list[CheckResult]) -> bool | None:
    """PASS if every rule that applies passed; None when no rule applied."""
    applicable = [r.passed for r in results if r.passed is not None]
    return all(applicable) if applicable else None


def load_checks(path: str | Path) -> list[Callable[[RunView], Any]]:
    path = Path(path)
    spec = importlib.util.spec_from_file_location(f"atm_checks_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load checks from {path}")
    module: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    checks = [getattr(module, name) for name in sorted(dir(module)) if name.startswith("check_")]
    if not checks:
        raise ValueError(f"{path} has no functions named check_*")
    return checks


def run_checks(store: RunStore, run: dict[str, Any], checks: list[Callable[[RunView], Any]]) -> list[CheckResult]:
    view = RunView(store, run)
    results = []
    for check in checks:
        name = check.__name__.removeprefix("check_").replace("_", " ")
        try:
            outcome = check(view)
            if isinstance(outcome, tuple):
                passed, message = (None if outcome[0] is None else bool(outcome[0])), str(outcome[1])
            else:
                passed, message = (None if outcome is None else bool(outcome)), ""
        except AssertionError as err:
            passed, message = False, str(err)
        except Exception as err:  # noqa: BLE001 - a crashing check is a failed check, with the reason
            passed, message = False, f"check crashed: {type(err).__name__}: {err}"
        results.append(CheckResult(name, passed, message))
    return results


def verdict(results: list[CheckResult]) -> dict[str, Any]:
    return {
        "passed": overall(results),
        "checks": [{"name": r.name, "passed": r.passed, "message": r.message} for r in results],
    }
