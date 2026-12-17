"""Client side of the cloud: config, and pushing local runs to AWS.

Push flow (big files never go through Lambda):

1. POST /v1/runs with the run's blob hashes  -> presigned PUT URLs for the blobs S3 lacks
2. PUT each missing blob straight to S3
3. PUT the run bundle last                  -> S3 event -> indexer Lambda -> DynamoDB
"""

from __future__ import annotations

import json
import os
import secrets
import hashlib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .serialize import canonical_json
from .store import RunStore

CONFIG_PATH = Path(os.environ.get("ATM_CONFIG", Path.home() / ".atm" / "config.json"))


class CloudError(RuntimeError):
    pass


def generate_key() -> tuple[str, str]:
    """A new API key and the SHA-256 hash to give the SAM stack."""
    key = "atm_" + secrets.token_urlsafe(32)
    return key, hashlib.sha256(key.encode("utf-8")).hexdigest()


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        raise CloudError("not logged in: run `atm cloud login --api URL --key KEY`")
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def save_config(api: str, key: str, project: str) -> Path:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Pasted keys often carry stray spaces or quotes; strip them so the hash matches.
    clean = {"api": api.strip().rstrip("/"), "key": key.strip().strip("\"'"), "project": project.strip()}
    CONFIG_PATH.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass
    return CONFIG_PATH


def _request(method: str, url: str, *, body: bytes | None = None, headers: dict[str, str] | None = None) -> Any:
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", "replace")[:300]
        raise CloudError(f"{method} {url.split('?')[0]} -> HTTP {err.code}: {detail}") from err
    except urllib.error.URLError as err:
        raise CloudError(f"cannot reach {url.split('?')[0]}: {err.reason}") from err
    return json.loads(data) if data else None


def _put_json(url: str, text: str) -> None:
    _request("PUT", url, body=text.encode("utf-8"), headers={"Content-Type": "application/json"})


def shareable(run: dict[str, Any]) -> dict[str, Any]:
    """A copy of the run without machine-local details (absolute paths, user folder names)."""
    out = {k: v for k, v in run.items() if k != "cwd"}
    command = run.get("command")
    if isinstance(command, list) and command:
        first = os.path.basename(str(command[0]).replace("\\", "/"))
        interpreter = first.lower().removesuffix(".exe")
        out["command"] = [("python" if interpreter.startswith("python") else first), *[str(c) for c in command[1:]]]
    return out


PUBLIC_API = "https://gp4jeuk1qc.execute-api.us-east-1.amazonaws.com"


def _api_and_headers(api: str | None) -> tuple[str, dict[str, str]]:
    try:
        config = load_config()
    except CloudError:
        config = {}
    base = (api or config.get("api") or PUBLIC_API).rstrip("/")
    headers = {"x-atm-key": config["key"]} if config.get("key") and base == config.get("api") else {}
    return base, headers


def list_project_runs(project: str, api: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    import urllib.parse

    base, headers = _api_and_headers(api)
    items: list[dict[str, Any]] = []
    cursor = None
    while len(items) < limit:
        query = "limit=100" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        page = _request("GET", f"{base}/v1/projects/{urllib.parse.quote(project)}/runs?{query}", headers=headers)
        items.extend(page.get("items", []))
        cursor = page.get("nextCursor")
        if not cursor:
            break
    return items[:limit]


def pull_run(store: RunStore, run_id: str, api: str | None = None) -> dict[str, Any]:
    """Download a run and every payload it references into the local store (public runs need no key)."""
    import urllib.parse

    from .serialize import sha256_json

    base, headers = _api_and_headers(api)
    detail = _request("GET", f"{base}/v1/runs/{urllib.parse.quote(run_id)}", headers=headers)
    store.blobs_dir.mkdir(parents=True, exist_ok=True)
    for digest, blob in (detail.get("blobs") or {}).items():
        if sha256_json(blob) != digest:
            raise CloudError(f"payload {digest[:12]} does not match its hash; refusing to store it")
        path = store.blobs_dir / f"{digest}.json"
        if not path.exists():
            path.write_text(canonical_json(blob), encoding="utf-8")
    run = {k: v for k, v in detail["run"].items() if k != "projectId"}
    store.save_run(run)
    return run


def push_run(store: RunStore, run: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
    config = config or load_config()
    digests = sorted(
        {s[k] for s in run.get("steps", []) for k in ("requestBlob", "responseBlob", "resultBlob") if s.get(k)}
    )
    plan = _request(
        "POST",
        f"{config['api']}/v1/runs",
        body=json.dumps({"projectId": config["project"], "runId": run["runId"], "blobs": digests}).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-atm-key": config["key"]},
    )
    for digest, url in plan.get("blobUrls", {}).items():
        _put_json(url, canonical_json(store.get_blob(digest)))
    _put_json(plan["bundleUrl"], json.dumps({**shareable(run), "projectId": config["project"]}, ensure_ascii=False))
    return {"uploaded": len(plan.get("blobUrls", {})), "alreadyStored": plan.get("alreadyStored", 0)}
