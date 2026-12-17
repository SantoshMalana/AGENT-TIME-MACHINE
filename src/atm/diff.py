"""Compare two runs step by step and find the first place they split.

Steps are aligned like `git diff` aligns lines, using a *decision signature* per step:

* model step -> what the model decided: ``model→tools[get_train_status]`` or ``model→answer``
* tool step  -> ``tool:get_train_status(<args-hash>)``

Request hashes are deliberately not used for alignment: after a fork every later request
contains the changed history, so request hashes would mark every later step as different.
Aligned steps are then compared by payload, so "same call, different result" is caught too.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Any

SAME = "same"
CHANGED = "changed"  # same decision, different result or wording
ONLY_A = "only-in-a"
ONLY_B = "only-in-b"
REPLACED = "replaced"  # different decision at this point


@dataclass
class DiffRow:
    kind: str
    a: dict[str, Any] | None
    b: dict[str, Any] | None
    note: str = ""


@dataclass
class RunDiff:
    a: dict[str, Any]
    b: dict[str, Any]
    rows: list[DiffRow] = field(default_factory=list)

    @property
    def first_divergence(self) -> DiffRow | None:
        return next((row for row in self.rows if row.kind != SAME), None)

    @property
    def identical(self) -> bool:
        return self.first_divergence is None

    @property
    def same_answer(self) -> bool:
        return (self.a.get("finalAnswer") or "").strip() == (self.b.get("finalAnswer") or "").strip()

    def tool_path(self, side: str) -> list[str]:
        run = self.a if side == "a" else self.b
        return [s["name"] for s in run.get("steps", []) if s["type"] == "tool"]

    def summary(self) -> dict[str, Any]:
        first = self.first_divergence
        changed_args = sum(
            1 for r in self.rows if r.kind == REPLACED and r.a and r.b and r.a["type"] == r.b["type"] == "tool" and r.a["name"] == r.b["name"]
        )
        changed_results = sum(1 for r in self.rows if r.kind == CHANGED and r.a and r.a["type"] == "tool")
        return {
            "identical": self.identical,
            "firstDivergence": _step_no(first),
            "sameFinalAnswer": self.same_answer,
            "sameToolOrder": self.tool_path("a") == self.tool_path("b"),
            "toolCallsWithDifferentArgs": changed_args,
            "toolCallsWithDifferentResults": changed_results,
            "stepsA": len(self.a.get("steps", [])),
            "stepsB": len(self.b.get("steps", [])),
        }


def _step_no(row: DiffRow | None) -> int | None:
    if row is None:
        return None
    step = row.b or row.a
    return step["n"] if step else None


def _payload_key(step: dict[str, Any]) -> str | None:
    if step["type"] == "model":
        return step.get("responseBlob")
    # contentHash ignores the toolUseId; older runs only have the blob hash.
    return step.get("contentHash") or step.get("resultBlob")


def _same_payload(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a["type"] == "tool" and a.get("contentHash") and b.get("contentHash"):
        return a["contentHash"] == b["contentHash"]
    return (a.get("responseBlob") or a.get("resultBlob")) == (b.get("responseBlob") or b.get("resultBlob"))


def _note_for_change(a: dict[str, Any], b: dict[str, Any]) -> str:
    if a["type"] == "tool":
        origin = b.get("origin", "")
        if origin == "overridden":
            return "tool result replaced by the fork"
        if origin == "simulated":
            return "side effect simulated in the fork"
        return "same call, different result"
    if a.get("signature") == "model→answer":
        return "different final answer"
    return "same decision, different wording"


def diff_runs(a: dict[str, Any], b: dict[str, Any]) -> RunDiff:
    steps_a = a.get("steps", [])
    steps_b = b.get("steps", [])
    sig_a = [s["signature"] for s in steps_a]
    sig_b = [s["signature"] for s in steps_b]
    result = RunDiff(a=a, b=b)

    matcher = difflib.SequenceMatcher(a=sig_a, b=sig_b, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            for sa, sb in zip(steps_a[i1:i2], steps_b[j1:j2]):
                same_payload = _same_payload(sa, sb)
                kind = SAME if same_payload else CHANGED
                note = "" if same_payload else _note_for_change(sa, sb)
                if same_payload and sb.get("origin") == "overridden":
                    kind, note = CHANGED, "tool result replaced by the fork"
                result.rows.append(DiffRow(kind, sa, sb, note))
        elif op == "replace":
            block_a, block_b = steps_a[i1:i2], steps_b[j1:j2]
            for k in range(max(len(block_a), len(block_b))):
                sa = block_a[k] if k < len(block_a) else None
                sb = block_b[k] if k < len(block_b) else None
                if sa and sb:
                    note = "different decision"
                    if sa["type"] == sb["type"] == "tool" and sa["name"] == sb["name"]:
                        note = "same tool, different arguments"
                    result.rows.append(DiffRow(REPLACED, sa, sb, note))
                elif sa:
                    result.rows.append(DiffRow(ONLY_A, sa, None, "only in the first run"))
                else:
                    result.rows.append(DiffRow(ONLY_B, None, sb, "only in the second run"))
        elif op == "delete":
            for sa in steps_a[i1:i2]:
                result.rows.append(DiffRow(ONLY_A, sa, None, "only in the first run"))
        elif op == "insert":
            for sb in steps_b[j1:j2]:
                result.rows.append(DiffRow(ONLY_B, None, sb, "only in the second run"))
    return result
