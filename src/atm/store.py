"""Local-first run store.

Layout (like git objects):

    .atm/
      runs/<runId>.json      run metadata + ordered steps
      blobs/<sha256>.json    request / response payloads, stored once
      LAST                   id of the most recent run

Runs are written after every step (atomic replace), so a crash still leaves a readable run.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .serialize import canonical_json, from_jsonable, sha256_json, to_jsonable

RUN_FORMAT = "atm.run/v1"


def new_run_id() -> str:
    """Sortable, unique id: run_20261217-101530_a1b2c3."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"run_{stamp}_{secrets.token_hex(3)}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


class RunNotFound(LookupError):
    pass


class RunStore:
    def __init__(self, root: str | os.PathLike[str] = ".atm") -> None:
        self.root = Path(root)
        self.runs_dir = self.root / "runs"
        self.blobs_dir = self.root / "blobs"

    # ---- blobs -------------------------------------------------------------
    def put_blob(self, obj: Any) -> str:
        """Store a payload once, keyed by the SHA-256 of its canonical JSON. Returns the hash."""
        digest = sha256_json(obj)
        path = self.blobs_dir / f"{digest}.json"
        if not path.exists():
            _atomic_write(path, canonical_json(obj))
        return digest

    def get_blob(self, digest: str) -> Any:
        path = self.blobs_dir / f"{digest}.json"
        with open(path, encoding="utf-8") as fh:
            return from_jsonable(json.load(fh))

    def has_blob(self, digest: str) -> bool:
        return (self.blobs_dir / f"{digest}.json").exists()

    # ---- runs --------------------------------------------------------------
    def save_run(self, run: dict[str, Any]) -> None:
        text = json.dumps(to_jsonable(run), indent=2, ensure_ascii=False)
        _atomic_write(self.runs_dir / f"{run['runId']}.json", text)

    def load_run(self, ref: str) -> dict[str, Any]:
        """Load by full id, unique prefix/suffix, or 'last'."""
        run_id = self.resolve(ref)
        with open(self.runs_dir / f"{run_id}.json", encoding="utf-8") as fh:
            return json.load(fh)

    def resolve(self, ref: str) -> str:
        if ref in ("last", "LAST", "@"):
            last = self.last_run_id()
            if not last:
                raise RunNotFound("no runs recorded yet")
            return last
        if (self.runs_dir / f"{ref}.json").exists():
            return ref
        ids = self.run_ids()
        matches = [i for i in ids if i.startswith(ref) or i.endswith(ref)]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise RunNotFound(f"no run matches '{ref}'")
        raise RunNotFound(f"'{ref}' matches {len(matches)} runs; use more characters")

    def run_ids(self) -> list[str]:
        if not self.runs_dir.exists():
            return []
        return sorted(p.stem for p in self.runs_dir.glob("run_*.json"))

    def list_runs(self) -> list[dict[str, Any]]:
        runs = []
        for run_id in self.run_ids():
            try:
                runs.append(self.load_run(run_id))
            except (OSError, json.JSONDecodeError):
                continue
        runs.sort(key=lambda r: r.get("createdAt", ""), reverse=True)
        return runs

    def set_last(self, run_id: str) -> None:
        _atomic_write(self.root / "LAST", run_id)

    def last_run_id(self) -> str | None:
        path = self.root / "LAST"
        if not path.exists():
            return None
        return path.read_text(encoding="utf-8").strip() or None
