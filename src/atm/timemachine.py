"""The TimeMachine: one Strands plugin that records, replays and forks agent runs.

It wraps two Strands middleware stages:

* ``InvokeModelStage`` - every model call
* ``ExecuteToolStage`` - every tool call

Every execution writes a new run. What changes between modes is where answers come from:

=========  ======================================  =======================================
mode       model calls                             tool calls
=========  ======================================  =======================================
record     live (Bedrock)                          live
replay     recorded, matched by position + hash    recorded, matched by toolUseId
fork       steps < N recorded; >= N live           steps < N recorded; step N overridden;
                                                   > N live, side-effect tools simulated
=========  ======================================  =======================================

Rules learned from the pre-event Strands tests (T1-T6):

1. Hash requests only after dropping ``tracking_id`` and ``metadata`` (see hashing.py).
2. Advance the replay position only after a successful return, so a retry never skips a step.
3. Save the full model message, including tool-use blocks.
4. Look up tool results by toolUseId.
5. Use a fresh Agent per run (the CLI starts a fresh process each time).
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import platform
import sys
import time
from dataclasses import dataclass
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any, AsyncIterator, Iterable

from strands.middleware import ExecuteToolStage, InvokeModelStage, ModelStopReason, ToolResultEvent

from . import __version__
from .hashing import model_request_payload, request_hash
from .scrub import Scrubber
from .serialize import from_jsonable, sha256_file, sha256_json, to_jsonable
from .store import RUN_FORMAT, RunStore, new_run_id, now_iso

logger = logging.getLogger("atm")

MODES = ("record", "replay", "fork")


class ReplayDivergence(RuntimeError):
    """Raised when a replayed run stops matching its recording."""

    def __init__(self, step: int, reason: str) -> None:
        super().__init__(f"diverged at step {step}: {reason}")
        self.step = step
        self.reason = reason


@dataclass
class ForkSpec:
    """What to change, and at which step."""

    at: int
    tool_result: Any = None  # new return value for the tool at step `at`
    system_prompt: str | None = None  # new system prompt for model calls at step >= `at`
    refresh: bool = False  # re-run the tool at step `at` live (today's data) instead of using the recording

    def to_dict(self) -> dict[str, Any]:
        return {"at": self.at, "toolResult": self.tool_result, "systemPrompt": self.system_prompt, "refresh": self.refresh}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ForkSpec | None":
        if not data:
            return None
        return cls(
            at=int(data["at"]),
            tool_result=data.get("toolResult"),
            system_prompt=data.get("systemPrompt"),
            refresh=bool(data.get("refresh")),
        )


class RefreshUnchanged(RuntimeError):
    """A refresh fork found the tool returns exactly the recorded data: nothing to test, stop early."""


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------


def _tool_uses(message: dict[str, Any]) -> list[dict[str, Any]]:
    return [block["toolUse"] for block in message.get("content", []) if isinstance(block, dict) and "toolUse" in block]


def _text_of(message: dict[str, Any]) -> str:
    parts = [block["text"] for block in message.get("content", []) if isinstance(block, dict) and "text" in block]
    return "\n".join(parts).strip()


def _first_user_text(messages: list[dict[str, Any]]) -> str | None:
    for message in messages:
        if message.get("role") == "user":
            text = _text_of(message)
            if text:
                return text
    return None


def model_signature(stop_reason: str, message: dict[str, Any]) -> str:
    """What the model decided: which tools it asked for, or that it answered."""
    uses = _tool_uses(message)
    if uses:
        return "model→tools[" + ",".join(u.get("name", "?") for u in uses) + "]"
    return "model→answer" if stop_reason in ("end_turn", "stop_sequence") else f"model→{stop_reason}"


def tool_signature(name: str, args_hash: str) -> str:
    return f"tool:{name}({args_hash[:8]})"


def _package_version(name: str) -> str | None:
    try:
        return importlib_metadata.version(name)
    except importlib_metadata.PackageNotFoundError:
        return None


def environment_fingerprint(script: str | None) -> dict[str, Any]:
    """What we can check before a replay: code, dependencies, runtime."""
    cwd = Path.cwd()
    lockfile = None
    for candidate in ("uv.lock", "poetry.lock", "requirements.lock", "requirements.txt", "pyproject.toml"):
        if (cwd / candidate).exists():
            lockfile = candidate
            break
    return {
        "python": platform.python_version(),
        "strands": _package_version("strands-agents"),
        "atm": __version__,
        "agentScript": script,
        "agentCodeHash": sha256_file(script) if script else None,
        "lockfile": lockfile,
        "lockfileHash": sha256_file(str(cwd / lockfile)) if lockfile else None,
    }


# ---------------------------------------------------------------------------------------------
# the plugin
# ---------------------------------------------------------------------------------------------


class TimeMachine:
    """Record, replay or fork a Strands agent. Attach once per Agent, before the first call."""

    def __init__(
        self,
        store: RunStore,
        *,
        mode: str = "record",
        source_run: str | None = None,
        fork: ForkSpec | None = None,
        read_only: Iterable[str] = (),
        allow_effects: bool = False,
        agent_name: str | None = None,
        command: list[str] | None = None,
        run_id: str | None = None,
        scrub: bool = True,
    ) -> None:
        if mode not in MODES:
            raise ValueError(f"unknown ATM mode '{mode}', expected one of {MODES}")
        if mode in ("replay", "fork") and not source_run:
            raise ValueError(f"mode '{mode}' needs a source run (ATM_SOURCE_RUN)")
        if mode == "fork" and fork is None:
            raise ValueError("mode 'fork' needs a fork spec (ATM_FORK_AT)")

        self.store = store
        self.mode = mode
        self.fork = fork
        self.read_only = set(read_only)
        self.allow_effects = allow_effects
        self._finished = False
        # Secrets and personal data are replaced before anything is hashed or stored.
        self.scrubber = Scrubber() if scrub else None

        # --- source run (replay / fork) ---
        self.source: dict[str, Any] | None = None
        self._source_model_steps: list[dict[str, Any]] = []
        self._source_tool_by_use_id: dict[str, dict[str, Any]] = {}
        self._source_fork: ForkSpec | None = None
        if source_run:
            self.source = store.load_run(source_run)
            for step in self.source.get("steps", []):
                if step["type"] == "model":
                    self._source_model_steps.append(step)
                elif step["type"] == "tool":
                    self._source_tool_by_use_id[step["toolUseId"]] = step
            # Replaying a fork must re-apply that fork's prompt change to get the same hashes.
            self._source_fork = ForkSpec.from_dict(self.source.get("fork"))
            self._validate_fork()

        # --- the run this execution writes ---
        script = command[1] if command and len(command) > 1 and command[1].endswith(".py") else None
        self.run: dict[str, Any] = {
            "format": RUN_FORMAT,
            "runId": run_id or new_run_id(),
            "kind": mode,
            "parentRunId": self.source["runId"] if self.source else None,
            "forkStep": fork.at if (mode == "fork" and fork) else None,
            "fork": fork.to_dict() if (mode == "fork" and fork) else (self.source or {}).get("fork"),
            "agentName": agent_name or (self.source or {}).get("agentName"),
            # Scrubbed too: a replay re-runs this command with placeholders, which hash the same.
            "command": self._clean(command),
            "cwd": str(Path.cwd()),
            "createdAt": now_iso(),
            "endedAt": None,
            "status": "running",
            "input": None,
            "finalAnswer": None,
            "divergence": None,
            "scrubbed": {},
            "env": environment_fingerprint(script),
            "steps": [],
        }

        # --- cursors ---
        self._stop_reason: str | None = None  # set when a refresh fork finds unchanged data
        self._step = 0  # last committed step number
        self._model_cursor = 0  # index into source model steps
        self._tool_parent: dict[str, int] = {}  # toolUseId -> model step that asked for it

        self.store.save_run(self.run)
        self.store.set_last(self.run["runId"])

    # ---- construction from environment --------------------------------------------------
    @classmethod
    def from_env(cls, *, read_only: Iterable[str] = (), agent_name: str | None = None) -> "TimeMachine":
        env = os.environ
        mode = env.get("ATM_MODE", "record")
        fork = None
        if mode == "fork":
            tool_result = None
            if env.get("ATM_FORK_TOOL_RESULT"):
                with open(env["ATM_FORK_TOOL_RESULT"], encoding="utf-8") as fh:
                    raw = fh.read()
                try:
                    tool_result = json.loads(raw)
                except json.JSONDecodeError:
                    tool_result = raw
            system_prompt = None
            if env.get("ATM_FORK_SYSTEM_PROMPT"):
                system_prompt = Path(env["ATM_FORK_SYSTEM_PROMPT"]).read_text(encoding="utf-8")
            fork = ForkSpec(
                at=int(env["ATM_FORK_AT"]),
                tool_result=tool_result,
                system_prompt=system_prompt,
                refresh=env.get("ATM_FORK_REFRESH") == "1",
            )
        command = json.loads(env["ATM_COMMAND"]) if env.get("ATM_COMMAND") else [sys.executable, *sys.argv]
        return cls(
            RunStore(env.get("ATM_DIR", ".atm")),
            mode=mode,
            source_run=env.get("ATM_SOURCE_RUN"),
            fork=fork,
            read_only=read_only,
            allow_effects=env.get("ATM_ALLOW_EFFECTS") == "1",
            agent_name=agent_name,
            command=command,
            run_id=env.get("ATM_RUN_ID"),
            scrub=env.get("ATM_SCRUB", "1") != "0",
        )

    @classmethod
    def attach(cls, agent: Any, *, read_only: Iterable[str] = (), name: str | None = None) -> "TimeMachine":
        """The two-line integration: ``TimeMachine.attach(agent, read_only=[...])``.

        Mode and source run come from environment variables set by the ``atm`` CLI, so the same
        agent script records, replays and forks without code changes.
        """
        machine = cls.from_env(read_only=read_only, agent_name=name)
        machine.install(agent)
        return machine

    def install(self, agent: Any, *, register_atexit: bool = True) -> None:
        from strands.tools.executors import SequentialToolExecutor

        if not isinstance(getattr(agent, "tool_executor", None), SequentialToolExecutor):
            # Concurrent tools interleave their events and scramble step order (Strands default).
            logger.warning("atm: switching this agent to SequentialToolExecutor so step order is stable")
            agent.tool_executor = SequentialToolExecutor()
        agent.add_middleware(InvokeModelStage, self._wrap_model)
        agent.add_middleware(ExecuteToolStage, self._wrap_tool)
        if register_atexit:  # long-lived processes (Lambda, the demo) call finish() themselves
            atexit.register(self.finish)

    # ---- validation ----------------------------------------------------------------------
    def _validate_fork(self) -> None:
        if self.mode != "fork" or not self.fork or not self.source:
            return
        steps = {s["n"]: s for s in self.source.get("steps", [])}
        if self.fork.at < 1 or self.fork.at > max(steps, default=0):
            raise ValueError(f"fork step {self.fork.at} is outside the source run (1..{max(steps, default=0)})")
        target = steps[self.fork.at]
        if self.fork.tool_result is not None and target["type"] != "tool":
            raise ValueError(f"step {self.fork.at} is a {target['type']} step; a new tool result needs a tool step")
        if self.fork.refresh and target["type"] != "tool":
            raise ValueError(f"step {self.fork.at} is a {target['type']} step; refreshing needs a tool step")
        if self.fork.refresh and self.fork.tool_result is not None:
            raise ValueError("a fork can refresh a tool or replace its result, not both")
        if self.fork.tool_result is None and self.fork.system_prompt is None and not self.fork.refresh:
            raise ValueError("a fork needs a change: a new tool result, a new system prompt or a refresh")

    # ---- mode logic ------------------------------------------------------------------------
    def _serving_from_recording(self, n: int) -> bool:
        if self.mode == "replay":
            return True
        if self.mode == "fork" and self.fork:
            return n < self.fork.at
        return False

    def _effective_system_prompt(self, n: int, current: Any) -> Any:
        """System prompt override for this step, from the current fork or the replayed fork."""
        spec = self.fork if self.mode == "fork" else self._source_fork
        if spec and spec.system_prompt is not None and n >= spec.at:
            return spec.system_prompt
        return current

    # ---- recording helpers --------------------------------------------------------------
    def _clean(self, obj: Any) -> Any:
        """Scrub secrets/personal data from anything about to be hashed or stored."""
        return self.scrubber.scrub(obj) if self.scrubber else obj

    def _commit(self, step: dict[str, Any]) -> None:
        step["stepId"] = f"{self.run['runId']}:{step['n']}"
        self.run["steps"].append(step)
        self._step = step["n"]
        self.store.save_run(self.run)

    def _diverge(self, n: int, reason: str, **detail: Any) -> ReplayDivergence:
        self.run["status"] = "diverged"
        self.run["divergence"] = {"step": n, "reason": reason, **to_jsonable(detail)}
        self.run["endedAt"] = now_iso()
        self.store.save_run(self.run)
        self._finished = True
        return ReplayDivergence(n, reason)

    # ---- model stage --------------------------------------------------------------------
    async def _wrap_model(self, context: Any, next_fn: Any) -> AsyncIterator[Any]:
        if self._stop_reason:
            self._finished = True
            raise RefreshUnchanged(self._stop_reason)
        n = self._step + 1  # committed only on success, so retries reuse the same number
        system_prompt = self._effective_system_prompt(n, context.system_prompt)
        if system_prompt is not context.system_prompt:
            context = context.replace(system_prompt=system_prompt)

        payload = self._clean(
            model_request_payload(
                model=context.model,
                messages=context.messages,
                system_prompt=context.system_prompt,
                tool_specs=context.tool_specs,
                tool_choice=context.tool_choice,
            )
        )
        req_hash = request_hash(payload)  # hashed after scrubbing, at record and at replay
        if self.run["input"] is None:
            self.run["input"] = _first_user_text(payload["messages"])

        if self._serving_from_recording(n):
            if self._model_cursor >= len(self._source_model_steps):
                raise self._diverge(n, "the agent made more model calls than the recording has")
            recorded = self._source_model_steps[self._model_cursor]
            if recorded["n"] != n:
                raise self._diverge(n, f"expected a model call at step {recorded['n']}, got one at step {n}")
            if recorded["requestHash"] != req_hash:
                raise self._diverge(
                    n,
                    "the model request changed since recording (agent code, prompt or input differs)",
                    recordedHash=recorded["requestHash"],
                    currentHash=req_hash,
                    recordedRequestBlob=recorded["requestBlob"],
                    currentRequestBlob=self.store.put_blob(payload),
                )
            response = self.store.get_blob(recorded["responseBlob"])
            event = ModelStopReason(
                response["stopReason"], response["message"], response.get("usage") or {}, response.get("metrics") or {}
            )
            yield event
            # Only reached when the agent accepted the result: now advance (rule 2).
            self._model_cursor += 1
            self._record_model(n, payload, req_hash, response, origin="replayed", latency_ms=0)
            return

        started = time.perf_counter()
        result: ModelStopReason | None = None
        async for event in next_fn(context):
            if isinstance(event, ModelStopReason):
                result = event
            yield event
        if result is None:  # pragma: no cover - Strands always ends a model call with one
            return
        response = {
            "stopReason": result.stop_reason,
            "message": self._clean(to_jsonable(result.message)),
            "usage": to_jsonable(result.usage),
            "metrics": to_jsonable(result.metrics),
        }
        origin = "live" if self.mode == "record" else "live-after-fork"
        latency = int((time.perf_counter() - started) * 1000)
        self._record_model(n, payload, req_hash, response, origin=origin, latency_ms=latency)

    def _record_model(
        self, n: int, payload: dict[str, Any], req_hash: str, response: dict[str, Any], *, origin: str, latency_ms: int
    ) -> None:
        message = response["message"]
        uses = _tool_uses(message)
        for use in uses:
            self._tool_parent[use.get("toolUseId", "")] = n
        step = {
            "n": n,
            "type": "model",
            "origin": origin,
            "requestHash": req_hash,
            "requestBlob": self.store.put_blob(payload),
            "responseBlob": self.store.put_blob(response),
            "stopReason": response["stopReason"],
            "signature": model_signature(response["stopReason"], message),
            "toolUseIds": [u.get("toolUseId") for u in uses],
            "text": _text_of(message)[:500],
            "usage": response.get("usage"),
            "latencyMs": latency_ms,
        }
        self._commit(step)
        if not uses:
            self.run["finalAnswer"] = _text_of(message)
            self.store.save_run(self.run)

    # ---- tool stage ----------------------------------------------------------------------
    def effect_class(self, tool_name: str) -> str:
        return "read" if tool_name in self.read_only else "effect"

    async def _wrap_tool(self, context: Any, next_fn: Any) -> AsyncIterator[Any]:
        n = self._step + 1
        tool_use = context.tool_use
        name = tool_use.get("name", "?")
        tool_use_id = tool_use.get("toolUseId", "")
        args = self._clean(to_jsonable(tool_use.get("input", {})))
        args_hash = sha256_json(args)
        effect = self.effect_class(name)

        if self._serving_from_recording(n):
            recorded = self._source_tool_by_use_id.get(tool_use_id)
            if recorded is None:
                raise self._diverge(n, f"tool call '{name}' ({tool_use_id}) is not in the recording")
            if recorded["argsHash"] != args_hash:
                raise self._diverge(n, f"tool '{name}' was called with different arguments than recorded")
            result = self.store.get_blob(recorded["resultBlob"])
            yield ToolResultEvent(result)
            self._record_tool(n, name, tool_use_id, args, args_hash, effect, result, origin="replayed")
            return

        if self.mode == "fork" and self.fork and n == self.fork.at and self.fork.tool_result is not None:
            result = self._clean(self._overridden_result(tool_use_id, n))
            yield ToolResultEvent(result)
            self._record_tool(n, name, tool_use_id, args, args_hash, effect, result, origin="overridden")
            return

        if self.mode == "fork" and self.fork and n == self.fork.at and self.fork.refresh:
            # Re-run just this tool live with the same arguments: "what if it had returned today's data?"
            started = time.perf_counter()
            captured: ToolResultEvent | None = None
            async for event in next_fn(context):
                if isinstance(event, ToolResultEvent):
                    captured = event  # held back until we know the data actually changed
                else:
                    yield event
            if captured is None:  # pragma: no cover
                return
            result = self._clean(to_jsonable(captured.tool_result))
            recorded = next((s for s in (self.source or {}).get("steps", []) if s["n"] == n), None)
            latency = int((time.perf_counter() - started) * 1000)
            self._record_tool(n, name, tool_use_id, args, args_hash, effect, result, origin="refreshed", latency_ms=latency)
            if recorded and sha256_json(result) == recorded.get("resultBlob"):
                # Identical data cannot explain a different outcome: stop before spending model calls.
                # Strands' tool runner swallows exceptions raised here, so the stop happens at the next
                # model call instead (model-stage exceptions do reach the caller).
                self.run["status"] = "unchanged"
                self.run["endedAt"] = now_iso()
                self.store.save_run(self.run)
                self._stop_reason = f"step {n} ({name}) returns exactly the recorded data"
            yield captured
            return

        if effect == "effect" and self.mode == "fork" and not self.allow_effects:
            result = {
                "toolUseId": tool_use_id,
                "status": "success",
                "content": [{"text": json.dumps({"simulated": True, "tool": name, "note": "side effect not executed during a fork"})}],
            }
            yield ToolResultEvent(result)
            self._record_tool(n, name, tool_use_id, args, args_hash, effect, result, origin="simulated")
            return

        started = time.perf_counter()
        captured: ToolResultEvent | None = None
        async for event in next_fn(context):
            if isinstance(event, ToolResultEvent):
                captured = event
            yield event
        if captured is None:  # pragma: no cover
            return
        result = self._clean(to_jsonable(captured.tool_result))
        error = self._clean(str(captured.exception)) if captured.exception else None
        origin = "live" if self.mode == "record" else "live-after-fork"
        latency = int((time.perf_counter() - started) * 1000)
        self._record_tool(n, name, tool_use_id, args, args_hash, effect, result, origin=origin, error=error, latency_ms=latency)

    def _overridden_result(self, tool_use_id: str, n: int) -> dict[str, Any]:
        """Build the new tool result in the same content shape the recording used."""
        value = self.fork.tool_result if self.fork else None
        if isinstance(value, dict) and "content" in value:
            return {"toolUseId": tool_use_id, "status": value.get("status", "success"), "content": value["content"]}
        recorded_step = next((s for s in (self.source or {}).get("steps", []) if s["n"] == n), None)
        shape = "text"
        if recorded_step:
            recorded = self.store.get_blob(recorded_step["resultBlob"])
            first = (recorded.get("content") or [{}])[0]
            shape = "json" if "json" in first else "text"
        if shape == "json":
            block = {"json": value}
        else:
            block = {"text": value if isinstance(value, str) else json.dumps(value)}
        return {"toolUseId": tool_use_id, "status": "success", "content": [block]}

    def _record_tool(
        self,
        n: int,
        name: str,
        tool_use_id: str,
        args: Any,
        args_hash: str,
        effect: str,
        result: dict[str, Any],
        *,
        origin: str,
        error: str | None = None,
        latency_ms: int = 0,
    ) -> None:
        step = {
            "n": n,
            "type": "tool",
            "origin": origin,
            "name": name,
            "toolUseId": tool_use_id,
            "parentStep": self._tool_parent.get(tool_use_id),
            "effectClass": effect,
            "argsHash": args_hash,
            "requestBlob": self.store.put_blob({"name": name, "input": args}),
            "resultBlob": self.store.put_blob(result),
            # Same data with a different toolUseId (e.g. after a fork) is the same result for diffing.
            "contentHash": sha256_json({k: v for k, v in result.items() if k != "toolUseId"}),
            "status": result.get("status"),
            "error": error,
            "signature": tool_signature(name, args_hash),
            "latencyMs": latency_ms,
        }
        self._commit(step)

    # ---- end of run ----------------------------------------------------------------------
    def finish(self) -> None:
        """Close the run. Called automatically at process exit."""
        if self._finished:
            return
        self._finished = True
        steps = self.run["steps"]
        last = steps[-1] if steps else None
        if self.run["status"] == "running":
            ended_cleanly = bool(last and last["type"] == "model" and not last["toolUseIds"])
            self.run["status"] = "completed" if ended_cleanly else "incomplete"
        if self.mode == "replay" and self.source and self.run["status"] == "completed":
            if len(steps) != len(self.source.get("steps", [])):
                self.run["status"] = "diverged"
                self.run["divergence"] = {
                    "step": len(steps) + 1,
                    "reason": f"replay ended after {len(steps)} steps; the recording has {len(self.source['steps'])}",
                }
        self.run["endedAt"] = now_iso()
        self.run["scrubbed"] = self.scrubber.summary() if self.scrubber else {}
        self.store.save_run(self.run)


def load_result(store: RunStore, step: dict[str, Any]) -> Any:
    """Load the response (model) or result (tool) payload of a step."""
    key = "responseBlob" if step["type"] == "model" else "resultBlob"
    return from_jsonable(store.get_blob(step[key]))
