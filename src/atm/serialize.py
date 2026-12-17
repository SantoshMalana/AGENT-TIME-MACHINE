"""JSON helpers: canonical encoding, hashing, and a bytes-safe round trip.

Recorded payloads must survive json.dumps / json.loads exactly, and hashes must not
depend on dict ordering, so everything goes through these helpers.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

_BYTES_KEY = "__atm_bytes__"


def to_jsonable(obj: Any) -> Any:
    """Convert an object into plain JSON types. Bytes become a tagged base64 dict."""
    if isinstance(obj, (bytes, bytearray)):
        return {_BYTES_KEY: base64.b64encode(bytes(obj)).decode("ascii")}
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    # Unknown objects (enums, datetimes, SDK types) are stored as their string form.
    return str(obj)


def from_jsonable(obj: Any) -> Any:
    """Reverse of to_jsonable: restore tagged bytes."""
    if isinstance(obj, dict):
        if set(obj.keys()) == {_BYTES_KEY}:
            return base64.b64decode(obj[_BYTES_KEY])
        return {k: from_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [from_jsonable(v) for v in obj]
    return obj


def canonical_json(obj: Any) -> str:
    """Stable JSON text: sorted keys, no extra whitespace, UTF-8 kept as-is."""
    return json.dumps(to_jsonable(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_json(obj: Any) -> str:
    """SHA-256 hex digest of the canonical JSON form of obj."""
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def sha256_file(path: str) -> str | None:
    """SHA-256 of a file's bytes, or None if it cannot be read."""
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None
