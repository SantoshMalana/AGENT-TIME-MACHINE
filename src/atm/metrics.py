"""Numbers that make the value concrete: model calls and tokens a replay avoided, time saved,
and how much storage content-addressing saves."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .store import RunStore


def _seconds(run: dict[str, Any]) -> float | None:
    try:
        start = datetime.fromisoformat(run["createdAt"])
        end = datetime.fromisoformat(run["endedAt"])
    except (KeyError, TypeError, ValueError):
        return None
    return max((end - start).total_seconds(), 0.0)


def step_tokens(step: dict[str, Any]) -> int:
    usage = step.get("usage") or {}
    return int(usage.get("totalTokens") or (usage.get("inputTokens") or 0) + (usage.get("outputTokens") or 0))


def run_tokens(run: dict[str, Any], *, live_only: bool = False) -> int:
    return sum(
        step_tokens(s)
        for s in run.get("steps", [])
        if s["type"] == "model" and (not live_only or s.get("origin", "").startswith("live"))
    )


def replay_savings(source: dict[str, Any], replay: dict[str, Any]) -> dict[str, Any]:
    """What serving from the recording avoided, compared with the original live run."""
    by_n = {s["n"]: s for s in source.get("steps", [])}
    served = [s for s in replay.get("steps", []) if s["type"] == "model" and s.get("origin") == "replayed"]
    effects = [s for s in replay.get("steps", []) if s["type"] == "tool" and s.get("effectClass") == "effect" and s.get("origin") == "replayed"]
    return {
        "modelCallsAvoided": len(served),
        "tokensAvoided": sum(step_tokens(by_n[s["n"]]) for s in served if s["n"] in by_n),
        "sideEffectsAvoided": len(effects),
        "liveSeconds": _seconds(source),
        "replaySeconds": _seconds(replay),
    }


def _uses_offline_model(store: RunStore, run: dict[str, Any]) -> bool:
    """True when the run's live model calls came from the offline stand-in model (atm demo), not Bedrock."""
    for s in run.get("steps", []):
        if s["type"] == "model" and s.get("origin", "").startswith("live") and s.get("requestBlob"):
            try:
                model = (store.get_blob(s["requestBlob"]) or {}).get("model") or {}
            except (OSError, ValueError, AttributeError):
                return False
            return str(model.get("model_id", "")).endswith("-offline")
    return False


def store_stats(store: RunStore) -> dict[str, Any]:
    """How much content-addressed storage saves: payload references vs unique payloads on disk."""
    runs = store.list_runs()
    refs = 0
    referenced: set[str] = set()
    for run in runs:
        for s in run.get("steps", []):
            for key in ("requestBlob", "responseBlob", "resultBlob"):
                if s.get(key):
                    refs += 1
                    referenced.add(s[key])
    blob_files = list(store.blobs_dir.glob("*.json")) if store.blobs_dir.exists() else []
    on_disk = sum(p.stat().st_size for p in blob_files)
    sizes = {p.stem: p.stat().st_size for p in blob_files}
    naive = 0
    for run in runs:
        for s in run.get("steps", []):
            for key in ("requestBlob", "responseBlob", "resultBlob"):
                naive += sizes.get(s.get(key, ""), 0)
    kinds: dict[str, int] = {}
    for run in runs:
        kinds[run.get("kind", "?")] = kinds.get(run.get("kind", "?"), 0) + 1
    return {
        "runs": len(runs),
        "byKind": kinds,
        "payloadReferences": refs,
        "uniquePayloads": len(referenced),
        "bytesOnDisk": on_disk,
        "bytesWithoutDedup": naive,
        "tokensSpentLive": sum(run_tokens(r, live_only=True) for r in runs),
        "offlineModelRuns": sum(1 for r in runs if _uses_offline_model(store, r)),
        "tokensServedFromRecordings": sum(
            step_tokens(s) for r in runs for s in r.get("steps", []) if s["type"] == "model" and s.get("origin") == "replayed"
        ),
    }
