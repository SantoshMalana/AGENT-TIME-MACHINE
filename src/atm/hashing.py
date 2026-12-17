"""Request normalisation for exact replay.

A model request is hashed so replay can prove it is on track. Strands adds fields that
change on every run (a random ``tracking_id`` and timing ``metadata`` on each message),
so only the parts the model actually sees are hashed: role + content of each message,
the system prompt, tool specs, tool choice and the stable model settings.
"""

from __future__ import annotations

from typing import Any

from .serialize import sha256_json, to_jsonable

# Model settings that change behaviour. Anything else (clients, sessions, regions) is ignored
# because it can contain object addresses that differ on every run.
_MODEL_KEYS = ("model_id", "temperature", "top_p", "max_tokens", "stop_sequences", "additional_request_fields")


def normalize_messages(messages: Any) -> list[dict[str, Any]]:
    """Keep only role and content: drops tracking_id, metadata and any other volatile keys."""
    out: list[dict[str, Any]] = []
    for message in messages or []:
        out.append({"role": message.get("role"), "content": to_jsonable(message.get("content", []))})
    return out


def model_fingerprint(model: Any) -> dict[str, Any]:
    """Stable subset of a model's configuration."""
    try:
        config = model.get_config() or {}
    except Exception:  # noqa: BLE001 - a model without config still replays by messages
        config = {}
    if not isinstance(config, dict):
        config = dict(getattr(config, "__dict__", {}))
    fingerprint = {key: to_jsonable(config[key]) for key in _MODEL_KEYS if key in config}
    fingerprint["provider"] = type(model).__name__
    return fingerprint


def model_request_payload(
    *,
    model: Any,
    messages: Any,
    system_prompt: Any,
    tool_specs: Any,
    tool_choice: Any,
) -> dict[str, Any]:
    """Everything that decides what the model will answer, in a hashable form."""
    return {
        "model": model_fingerprint(model),
        "system_prompt": to_jsonable(system_prompt),
        "messages": normalize_messages(messages),
        "tool_specs": to_jsonable(tool_specs or []),
        "tool_choice": to_jsonable(tool_choice),
    }


def request_hash(payload: dict[str, Any]) -> str:
    return sha256_json(payload)
