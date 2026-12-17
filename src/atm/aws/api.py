"""HTTP API Lambda (API Gateway HTTP API, payload format 2.0).

Routes
------
POST /v1/runs                          write: presigned S3 upload URLs for a run (needs x-atm-key)
GET  /v1/projects/{projectId}/runs     read:  newest runs, 25 per page (?cursor=)
GET  /v1/runs/{runId}                  read:  the run plus every payload it references
GET  /v1/runs/{runId}?view=status      read:  just its status (cheap; the dashboard polls it)
GET  /v1/diff?a={runId}&b={runId}      read:  aligned steps and the first divergence

Reads need the key, except for the public demo project: the dashboard ships no key, because
anything inside a public JavaScript bundle can be read by anyone.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from botocore.exceptions import ClientError

from ..diff import diff_runs
from .common import (
    blob_key,
    bucket_name,
    bundle_key,
    from_dynamo,
    key_is_valid,
    public_projects,
    read_json,
    run_pk,
    s3,
    table,
)

logger = logging.getLogger()
logger.setLevel(logging.INFO)

RUN_ID = re.compile(r"^run_[0-9]{8}-[0-9]{6}_[0-9a-f]{6}$")
PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_BLOBS = 500
UPLOAD_TTL_SECONDS = 900
MAX_RESPONSE_BYTES = 5_500_000  # Lambda's synchronous response limit is 6 MB


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _response(status: int, body: Any) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body, default=str)}


def _authorized(event: dict[str, Any]) -> bool:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    return key_is_valid(headers.get("x-atm-key"))


def _require_read(event: dict[str, Any], project_id: str) -> None:
    if project_id not in public_projects() and not _authorized(event):
        raise ApiError(401, "unauthorized", "this project needs an x-atm-key header")


def _body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as err:
        raise ApiError(400, "bad_json", f"body is not JSON: {err}") from err
    if not isinstance(data, dict):
        raise ApiError(400, "bad_body", "body must be a JSON object")
    return data


def _exists(key: str) -> bool:
    try:
        s3().head_object(Bucket=bucket_name(), Key=key)
        return True
    except ClientError as err:
        if err.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def _put_url(key: str) -> str:
    return s3().generate_presigned_url(
        "put_object",
        Params={"Bucket": bucket_name(), "Key": key, "ContentType": "application/json"},
        ExpiresIn=UPLOAD_TTL_SECONDS,
    )


# ---- routes ----------------------------------------------------------------------------------


def create_upload(event: dict[str, Any]) -> dict[str, Any]:
    if not _authorized(event):
        raise ApiError(401, "unauthorized", "pushing runs needs a valid x-atm-key header")
    body = _body(event)
    project_id, run_id, blobs = body.get("projectId", ""), body.get("runId", ""), body.get("blobs", [])
    if not PROJECT_ID.match(project_id):
        raise ApiError(400, "bad_project", "projectId must be lowercase letters, digits and dashes")
    if not RUN_ID.match(run_id):
        raise ApiError(400, "bad_run_id", "runId must look like run_20261217-101530_a1b2c3")
    if not isinstance(blobs, list) or len(blobs) > MAX_BLOBS or not all(isinstance(b, str) and SHA256.match(b) for b in blobs):
        raise ApiError(400, "bad_blobs", f"blobs must be a list of at most {MAX_BLOBS} sha256 hex digests")

    unique = sorted(set(blobs))
    with ThreadPoolExecutor(max_workers=8) as pool:
        present = dict(zip(unique, pool.map(lambda d: _exists(blob_key(d)), unique)))
    missing = [d for d in unique if not present[d]]
    return _response(
        200,
        {
            "bundleUrl": _put_url(bundle_key(project_id, run_id)),
            "blobUrls": {d: _put_url(blob_key(d)) for d in missing},
            "alreadyStored": len(unique) - len(missing),
        },
    )


def list_runs(event: dict[str, Any], project_id: str) -> dict[str, Any]:
    if not PROJECT_ID.match(project_id):
        raise ApiError(400, "bad_project", "invalid projectId")
    _require_read(event, project_id)
    from boto3.dynamodb.conditions import Key

    params = event.get("queryStringParameters") or {}
    try:
        limit = max(1, min(int(params.get("limit", 25)), 100))
    except (TypeError, ValueError) as err:
        raise ApiError(400, "bad_limit", "limit must be a number between 1 and 100") from err
    query: dict[str, Any] = {
        "KeyConditionExpression": Key("PK").eq(run_pk(project_id)) & Key("SK").begins_with("RUN#"),
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if params.get("cursor"):
        try:
            start = json.loads(base64.urlsafe_b64decode(params["cursor"].encode("ascii")).decode("utf-8"))
        except (ValueError, UnicodeError) as err:
            raise ApiError(400, "bad_cursor", "cursor is not valid; use nextCursor from the previous page") from err
        if not isinstance(start, dict) or start.get("PK") != run_pk(project_id):
            raise ApiError(400, "bad_cursor", "cursor does not belong to this project")
        query["ExclusiveStartKey"] = start
    page = table().query(**query)
    items = [from_dynamo({k: v for k, v in item.items() if k not in ("PK", "SK", "GSI1PK", "GSI1SK")}) for item in page.get("Items", [])]
    cursor = None
    if page.get("LastEvaluatedKey"):
        cursor = base64.urlsafe_b64encode(json.dumps(page["LastEvaluatedKey"]).encode("utf-8")).decode("ascii")
    return _response(200, {"items": items, "nextCursor": cursor})


def _run_meta(run_id: str) -> dict[str, Any]:
    if not RUN_ID.match(run_id):
        raise ApiError(400, "bad_run_id", "invalid runId")
    from boto3.dynamodb.conditions import Key

    items = table().query(IndexName="GSI1", KeyConditionExpression=Key("GSI1PK").eq(f"RUN#{run_id}"), Limit=1).get("Items", [])
    if not items:
        raise ApiError(404, "not_found", "This run doesn't exist or has expired (runs are kept for 180 days).")
    return items[0]


def _load_run(event: dict[str, Any], run_id: str) -> dict[str, Any]:
    return _load_run_and_meta(event, run_id)[0]


def _load_run_and_meta(event: dict[str, Any], run_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    meta = _run_meta(run_id)
    _require_read(event, meta["projectId"])
    return read_json(meta["bundleKey"]), meta


def get_run_status(event: dict[str, Any], run_id: str) -> dict[str, Any]:
    """DynamoDB only, no S3: what a page needs to poll a running root-cause search."""
    meta = _run_meta(run_id)
    _require_read(event, meta["projectId"])
    return _response(
        200,
        {
            "runId": run_id,
            "meta": {
                "projectId": meta.get("projectId"),
                "bisectStatus": meta.get("bisectStatus"),
                "bisectError": meta.get("bisectError"),
                "bisectProgress": meta.get("bisectProgress"),
            },
            "rootCauseStep": from_dynamo(meta.get("rootCauseStep")),
        },
    )


def get_run(event: dict[str, Any], run_id: str) -> dict[str, Any]:
    if ((event.get("queryStringParameters") or {}).get("view")) == "status":
        return get_run_status(event, run_id)
    run, meta = _load_run_and_meta(event, run_id)
    digests = sorted(
        {s[k] for s in run.get("steps", []) for k in ("requestBlob", "responseBlob", "resultBlob") if s.get(k)}
    )
    with ThreadPoolExecutor(max_workers=8) as pool:
        blobs = dict(zip(digests, pool.map(lambda d: read_json(blob_key(d)), digests)))
    body = {
        "run": run,
        "blobs": blobs,
        "meta": {
            "projectId": meta.get("projectId"),
            "bisectStatus": meta.get("bisectStatus"),
            "bisectError": meta.get("bisectError"),
        },
    }
    if len(json.dumps(body, default=str)) > MAX_RESPONSE_BYTES:
        raise ApiError(413, "run_too_large", "this run is too large to return in one response; view it with `atm show`")
    return _response(200, body)


def get_diff(event: dict[str, Any]) -> dict[str, Any]:
    params = event.get("queryStringParameters") or {}
    if not params.get("a") or not params.get("b"):
        raise ApiError(400, "missing_runs", "use /v1/diff?a=<runId>&b=<runId>")
    a, b = _load_run(event, params["a"]), _load_run(event, params["b"])
    result = diff_runs(a, b)
    first = result.first_divergence
    rows = [
        {"kind": r.kind, "note": r.note, "a": r.a["n"] if r.a else None, "b": r.b["n"] if r.b else None, "first": r is first}
        for r in result.rows
    ]
    return _response(200, {"a": a["runId"], "b": b["runId"], "rows": rows, "summary": result.summary()})


# ---- entry point ----------------------------------------------------------------------------


def handler(event: dict[str, Any], _context: Any = None) -> dict[str, Any]:
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "")
    try:
        if method == "POST" and path == "/v1/runs":
            return create_upload(event)
        if method == "GET":
            m = re.fullmatch(r"/v1/projects/([^/]+)/runs", path)
            if m:
                return list_runs(event, m.group(1))
            m = re.fullmatch(r"/v1/runs/([^/]+)", path)
            if m:
                return get_run(event, m.group(1))
            if path == "/v1/diff":
                return get_diff(event)
            if path in ("/", "/v1", "/v1/health"):
                return _response(200, {"ok": True, "service": "agent-time-machine"})
        raise ApiError(404, "no_route", f"{method} {path} is not a route")
    except ApiError as err:
        return _response(err.status, {"error": {"code": err.code, "message": err.message}})
    except Exception:  # noqa: BLE001
        logger.exception("unhandled error on %s %s", method, path)
        return _response(500, {"error": {"code": "internal", "message": "internal error"}})
