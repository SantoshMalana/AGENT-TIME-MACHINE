"""Indexer Lambda: an uploaded run bundle in S3 becomes Run + Step items in DynamoDB.

Idempotent by design: S3 can deliver the same event more than once, and every item key is
derived from the projectId, runId and step number. A second delivery writes the same items
again (a plain overwrite), and there are no counters a duplicate could double.
"""

from __future__ import annotations

import logging
import urllib.parse
from typing import Any

from .common import (
    BUNDLE_PREFIX,
    MAX_ANSWER_CHARS,
    read_json,
    run_pk,
    run_sk,
    step_pk,
    step_sk,
    table,
    to_dynamo,
)

logger = logging.getLogger()
logger.setLevel(logging.INFO)

STEP_FIELDS = (
    "n", "type", "origin", "name", "toolUseId", "parentStep", "effectClass", "signature",
    "stopReason", "status", "requestHash", "argsHash", "requestBlob", "responseBlob", "resultBlob", "latencyMs",
)


def _usage(run: dict[str, Any]) -> dict[str, int]:
    """Model calls and tokens, split into live (paid) and served from a recording (free)."""
    from ..metrics import step_tokens

    out = {"modelCallsLive": 0, "modelCallsReplayed": 0, "tokensLive": 0, "tokensReplayed": 0}
    for step in run.get("steps", []):
        if step.get("type") != "model":
            continue
        kind = "Replayed" if step.get("origin") == "replayed" else "Live"
        out[f"modelCalls{kind}"] += 1
        out[f"tokens{kind}"] += step_tokens(step)
    return out


def run_item(run: dict[str, Any], project_id: str, key: str) -> dict[str, Any]:
    verdict = run.get("verdict") or {}
    return {
        "PK": run_pk(project_id),
        "SK": run_sk(run.get("createdAt", ""), run["runId"]),
        "GSI1PK": f"RUN#{run['runId']}",
        "GSI1SK": "META",
        "projectId": project_id,
        "runId": run["runId"],
        "kind": run.get("kind"),
        "parentRunId": run.get("parentRunId"),
        "forkStep": run.get("forkStep"),
        "agentName": run.get("agentName"),
        "status": run.get("status"),
        "createdAt": run.get("createdAt"),
        "input": (run.get("input") or "")[:MAX_ANSWER_CHARS],
        "finalAnswer": (run.get("finalAnswer") or "")[:MAX_ANSWER_CHARS],
        "stepCount": len(run.get("steps", [])),
        # True / False, "n/a" when no rule applied, None when never checked
        "verdict": ("n/a" if verdict.get("passed") is None else verdict.get("passed")) if verdict else None,
        "purpose": run.get("purpose"),
        "rootCauseStep": ((run.get("bisect") or {}).get("rootCause") or {}).get("step"),
        "bundleKey": key,
        **_usage(run),
    }


def index_bundle(key: str) -> dict[str, Any]:
    parts = key[len(BUNDLE_PREFIX):].split("/")
    if not key.startswith(BUNDLE_PREFIX) or len(parts) != 2 or not parts[1].endswith(".json"):
        logger.warning("skipping unexpected key %s", key)
        return {"skipped": key}
    project_id = parts[0]
    try:
        run = read_json(key)
        run["runId"], run["steps"]  # noqa: B018 - minimal shape check
    except (ValueError, KeyError, TypeError) as err:
        # A corrupt upload must not be retried forever by S3's async invoke: log it and move on.
        logger.error("skipping malformed bundle %s: %s", key, err)
        return {"skipped": key, "reason": "malformed bundle"}
    tbl = table()
    item = run_item(run, project_id, key)
    if run.get("bisect"):
        item["bisectStatus"] = "done"
    # update_item, not put_item: attributes written by others (the playground's bisectStatus and
    # bisectError) must survive a re-index of the same run.
    item_key = {"PK": item.pop("PK"), "SK": item.pop("SK")}
    fields = list(item.items())
    tbl.update_item(
        Key=item_key,
        UpdateExpression="SET " + ", ".join(f"#f{i} = :v{i}" for i in range(len(fields))),
        ExpressionAttributeNames={f"#f{i}": name for i, (name, _) in enumerate(fields)},
        ExpressionAttributeValues={f":v{i}": value for i, (_, value) in enumerate(to_dynamo(fields))},
    )
    with tbl.batch_writer(overwrite_by_pkeys=["PK", "SK"]) as batch:
        for step in run.get("steps", []):
            item = {k: step[k] for k in STEP_FIELDS if k in step and step[k] is not None}
            item.update({"PK": step_pk(run["runId"]), "SK": step_sk(step["n"]), "runId": run["runId"]})
            batch.put_item(Item=to_dynamo(item))
    logger.info("indexed %s (%d steps)", run["runId"], len(run.get("steps", [])))
    return {"indexed": run["runId"], "steps": len(run.get("steps", []))}


def handler(event: dict[str, Any], _context: Any = None) -> dict[str, Any]:
    results = []
    for record in event.get("Records", []):
        key = urllib.parse.unquote_plus(record["s3"]["object"]["key"])
        results.append(index_bundle(key))
    return {"results": results}
