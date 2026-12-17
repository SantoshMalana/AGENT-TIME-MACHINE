"""Playground runner Lambda: lets anyone try Agent Time Machine from the dashboard.

It runs the real Fog Mode Strands agent on Amazon Bedrock inside Lambda:

POST /v1/play/ask     {"question"}                                  record a new run       (sync)
POST /v1/play/replay  {"runId"}                                     exact replay, no model (sync)
POST /v1/play/fork    {"runId", "at", "toolResult" | "systemPrompt"} fork one step          (sync)
POST /v1/play/bisect  {"runId"}                                     automatic root cause   (async)

Guard rails, because these routes are public and call a paid model:
* only the built-in Fog Mode agent ever runs (no user code);
* inputs are size-limited; personal data is scrubbed before anything is stored;
* a daily cap and a per-visitor cap (hashed IP) in DynamoDB; API Gateway throttling on top;
* results go to the separate public "playground" project, so the featured story stays clean.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from botocore.exceptions import ClientError

from .common import (
    PLAYGROUND_PROJECT,
    blob_key,
    bucket_name,
    bundle_key,
    public_projects,
    read_json,
    s3,
    table,
    to_dynamo,
)

logger = logging.getLogger()
logger.setLevel(logging.INFO)

RUN_ID = re.compile(r"^run_[0-9]{8}-[0-9]{6}_[0-9a-f]{6}$")
MAX_QUESTION = 400
MAX_EDIT = 4000
COST = {"ask": 1, "fork": 1, "replay": 0, "bisect": 8}  # bisect: up to 4 tries + 4 control reruns


class PlayError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _response(status: int, body: Any) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body, default=str)}


# ---- quotas ----------------------------------------------------------------------------------


def _charge(action: str, ip: str) -> None:
    """Atomic daily counters; refuse with 429 once a cap is reached."""
    cost = COST[action]
    if cost == 0:
        return
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    expires = int(time.time()) + 3 * 86400
    visitor = hashlib.sha256(f"{day}:{ip}".encode()).hexdigest()[:16]  # never store the raw IP
    limits = [  # visitor first, so one heavy visitor cannot use up the shared daily budget
        (f"VISITOR#{day}#{visitor}", int(os.environ.get("ATM_PLAY_PER_VISITOR_LIMIT", "30")), "you've reached today's playground limit; please try again tomorrow"),
        (f"DAY#{day}", int(os.environ.get("ATM_PLAY_DAILY_LIMIT", "300")), "today's playground budget is used up; please try again tomorrow"),
    ]
    for sk, limit, message in limits:
        try:
            table().update_item(
                Key={"PK": "QUOTA", "SK": sk},
                UpdateExpression="ADD #c :n SET expiresAt = :e",
                ConditionExpression="attribute_not_exists(#c) OR #c <= :max",
                ExpressionAttributeNames={"#c": "count"},
                ExpressionAttributeValues={":n": cost, ":e": expires, ":max": limit - cost},
            )
        except ClientError as err:
            if err.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise PlayError(429, "quota", message) from err
            raise


# ---- S3 <-> local store ----------------------------------------------------------------------


def _meta(run_id: str) -> dict[str, Any]:
    from boto3.dynamodb.conditions import Key

    items = table().query(IndexName="GSI1", KeyConditionExpression=Key("GSI1PK").eq(f"RUN#{run_id}"), Limit=1).get("Items", [])
    if not items:
        raise PlayError(404, "not_found", f"run {run_id} was not found")
    return items[0]


def _materialize(store_root: Path, run_id: str) -> dict[str, Any]:
    """Copy a public run and every payload it references from S3 into a local run store."""
    if not RUN_ID.match(run_id or ""):
        raise PlayError(400, "bad_run_id", "runId must look like run_20261217-101530_a1b2c3")
    meta = _meta(run_id)
    if meta.get("projectId") not in public_projects():
        raise PlayError(403, "not_public", "only public runs can be used in the playground")
    run = read_json(meta["bundleKey"])
    if run.get("agentName") != "fog-mode":
        raise PlayError(400, "unsupported_agent", "the playground can only re-run the Fog Mode demo agent")
    (store_root / "runs").mkdir(parents=True, exist_ok=True)
    (store_root / "blobs").mkdir(parents=True, exist_ok=True)
    for digest in _digests(run):
        body = s3().get_object(Bucket=bucket_name(), Key=blob_key(digest))["Body"].read()
        (store_root / "blobs" / f"{digest}.json").write_bytes(body)
    (store_root / "runs" / f"{run_id}.json").write_text(json.dumps(run), encoding="utf-8")
    return run


def _digests(run: dict[str, Any]) -> set[str]:
    return {s[k] for s in run.get("steps", []) for k in ("requestBlob", "responseBlob", "resultBlob") if s.get(k)}


def _publish(store_root: Path, run: dict[str, Any], project: str) -> None:
    """Upload a run's new payloads and its bundle, then index it right away (no waiting for the S3 event)."""
    from .indexer import index_bundle

    for digest in _digests(run):
        key = blob_key(digest)
        try:
            s3().head_object(Bucket=bucket_name(), Key=key)
        except ClientError:
            body = (store_root / "blobs" / f"{digest}.json").read_bytes()
            s3().put_object(Bucket=bucket_name(), Key=key, Body=body, ContentType="application/json")
    key = bundle_key(project, run["runId"])
    s3().put_object(
        Bucket=bucket_name(), Key=key, Body=json.dumps({**run, "projectId": project}).encode("utf-8"), ContentType="application/json"
    )
    index_bundle(key)  # the S3 event will index it again; that is idempotent


def _set_meta(run: dict[str, Any], project: str, **fields: Any) -> None:
    from .common import run_pk, run_sk

    names = {f"#{k}": k for k in fields}
    values = {f":{k}": v for k, v in fields.items()}
    table().update_item(
        Key={"PK": run_pk(project), "SK": run_sk(run.get("createdAt", ""), run["runId"])},
        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=to_dynamo(values),
    )


# ---- the agent -------------------------------------------------------------------------------


def _factory():
    from ..demo import fog

    if os.environ.get("ATM_PLAY_OFFLINE") == "1":  # tests and emergencies: no Bedrock
        from ..demo.policy_model import FogPolicyModel

        return lambda: fog.build_agent(model=FogPolicyModel())
    return lambda: fog.build_agent()


def _run(store_root: Path, **kw: Any) -> dict[str, Any]:
    from ..demo import fog
    from ..session import run_agent
    from ..store import RunStore

    return run_agent(RunStore(store_root), _factory(), read_only=fog.READ_ONLY_TOOLS, agent_name="fog-mode", **kw)


def _check(store_root: Path, run: dict[str, Any]) -> dict[str, Any]:
    from ..checks import run_checks, verdict
    from ..demo.fog_checks import CHECKS
    from ..store import RunStore

    store = RunStore(store_root)
    if run.get("status") == "completed":
        run["verdict"] = verdict(run_checks(store, run, CHECKS))
        store.save_run(run)
    return run


def _summary(run: dict[str, Any]) -> dict[str, Any]:
    from ..demo.fog import clean_answer

    return {
        "runId": run["runId"],
        "kind": run["kind"],
        "status": run["status"],
        "passed": (run.get("verdict") or {}).get("passed"),
        "finalAnswer": clean_answer(run.get("finalAnswer") or ""),
        "steps": len(run.get("steps", [])),
    }


# ---- actions ---------------------------------------------------------------------------------


def ask(body: dict[str, Any], root: Path) -> dict[str, Any]:
    question = str(body.get("question") or "").strip()
    if not 5 <= len(question) <= MAX_QUESTION:
        raise PlayError(400, "bad_question", f"the question must be 5 to {MAX_QUESTION} characters")
    run = _check(root, _run(root, question=question))
    _publish(root, run, PLAYGROUND_PROJECT)
    return _summary(run)


def replay(body: dict[str, Any], root: Path) -> dict[str, Any]:
    source = _materialize(root, str(body.get("runId") or ""))
    run = _check(root, _run(root, mode="replay", source=source["runId"]))
    _publish(root, run, PLAYGROUND_PROJECT)
    from ..diff import diff_runs

    return {**_summary(run), "identical": diff_runs(source, run).identical and run["status"] == "completed"}


def fork(body: dict[str, Any], root: Path) -> dict[str, Any]:
    from ..timemachine import ForkSpec

    source = _materialize(root, str(body.get("runId") or ""))
    try:
        at = int(body.get("at"))
    except (TypeError, ValueError) as err:
        raise PlayError(400, "bad_step", "at must be a step number") from err
    steps = {s["n"]: s for s in source.get("steps", [])}
    if at not in steps:
        raise PlayError(400, "bad_step", f"step {at} does not exist (1..{len(steps)})")
    tool_result, prompt = body.get("toolResult"), body.get("systemPrompt")
    if (tool_result is None) == (prompt is None):
        raise PlayError(400, "bad_change", "send exactly one change: toolResult or systemPrompt")
    if len(json.dumps(tool_result if tool_result is not None else prompt)) > MAX_EDIT:
        raise PlayError(400, "too_large", f"the change must be under {MAX_EDIT} characters")
    if tool_result is not None and steps[at]["type"] != "tool":
        raise PlayError(400, "bad_step", f"step {at} is a model step; a new tool result needs a tool step")
    if prompt is not None and not isinstance(prompt, str):
        raise PlayError(400, "bad_change", "systemPrompt must be text")
    spec = ForkSpec(at=at, tool_result=tool_result, system_prompt=prompt)
    run = _check(root, _run(root, mode="fork", source=source["runId"], fork=spec))
    _publish(root, run, PLAYGROUND_PROJECT)
    return _summary(run)


def bisect(body: dict[str, Any], root: Path) -> dict[str, Any]:
    """Runs in the async invocation: tries each tool step with fresh data, saves the report."""
    from ..bisect import NothingToBisect, bisect_run
    from ..demo.fog_checks import CHECKS
    from ..store import RunStore
    from ..timemachine import ForkSpec

    source = _materialize(root, str(body.get("runId") or ""))
    store = RunStore(root)
    previous = os.environ.get("FOG_FEED")
    os.environ["FOG_FEED"] = "recovered"  # the feed has come back: re-fetching shows what was true
    trials: list[dict[str, Any]] = []

    def runner(step: int, change: dict[str, Any]) -> dict[str, Any]:
        spec = ForkSpec(at=step, refresh=bool(change.get("refresh")), tool_result=change.get("toolResult"))
        run = _run(root, mode="fork", source=source["runId"], fork=spec)
        trials.append(run)
        return run

    try:
        # 4 tries plus 4 control reruns: 4/4 vs 0/4 gives p = 0.014, clear of the 0.05 line.
        report = bisect_run(
            store, source, CHECKS, runner, repeats=4, stop_at_first=False, placebo=True,
            on_progress=lambda msg: _progress(source, msg),
        )
    except NothingToBisect as err:
        _set_meta(source, PLAYGROUND_PROJECT, bisectStatus="nothing", bisectError=str(err))
        return {"status": "nothing", "message": str(err)}
    finally:
        if previous is None:
            os.environ.pop("FOG_FEED", None)
        else:
            os.environ["FOG_FEED"] = previous
    for trial in trials:
        _publish(root, store.load_run(trial["runId"]), PLAYGROUND_PROJECT)
    _publish(root, store.load_run(source["runId"]), PLAYGROUND_PROJECT)
    root_cause = report.get("rootCause")
    _set_meta(
        source, PLAYGROUND_PROJECT, bisectStatus="done",
        bisectProgress=f"finished: root cause step {root_cause['step']}" if root_cause else "finished: no single step explains it",
    )
    return {"status": "done", "rootCause": report["rootCause"]}


def _progress(source: dict[str, Any], message: str) -> None:
    """Live progress for the dashboard ("step 2: try 3/4, re-fetching it live")."""
    try:
        _set_meta(source, PLAYGROUND_PROJECT, bisectProgress=message[:200])
    except Exception:  # noqa: BLE001 - progress is cosmetic; never fail the search over it
        logger.warning("could not record bisect progress", exc_info=True)


def quota_left(ip: str) -> dict[str, Any]:
    """Runs left today for this visitor and for everyone, so the page can show it before you click."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    visitor = hashlib.sha256(f"{day}:{ip}".encode()).hexdigest()[:16]

    def used(sk: str) -> int:
        item = table().get_item(Key={"PK": "QUOTA", "SK": sk}).get("Item") or {}
        return int(item.get("count", 0))

    per_visitor = int(os.environ.get("ATM_PLAY_PER_VISITOR_LIMIT", "30"))
    daily = int(os.environ.get("ATM_PLAY_DAILY_LIMIT", "300"))
    return {
        "visitorLeft": max(per_visitor - used(f"VISITOR#{day}#{visitor}"), 0),
        "dailyLeft": max(daily - used(f"DAY#{day}"), 0),
        "visitorLimit": per_visitor,
        "costs": COST,
    }


def precheck(action: str, body: dict[str, Any]) -> dict[str, Any] | None:
    """Everything that can be refused without running the agent, so a refused request costs nothing.

    Returns a response to send without charging (an already running search), or None to go on.
    """
    if action == "ask":
        question = str(body.get("question") or "").strip()
        if not 5 <= len(question) <= MAX_QUESTION:
            raise PlayError(400, "bad_question", f"the question must be 5 to {MAX_QUESTION} characters")
        return None
    run_id = str(body.get("runId") or "")
    if not RUN_ID.match(run_id):
        raise PlayError(400, "bad_run_id", "runId must look like run_20261217-101530_a1b2c3")
    meta = _meta(run_id)
    if meta.get("projectId") not in public_projects():
        raise PlayError(403, "not_public", "only public runs can be used in the playground")
    if meta.get("agentName") != "fog-mode":
        raise PlayError(400, "unsupported_agent", "the playground can only re-run the Fog Mode demo agent")
    if action == "fork":
        try:
            at = int(body.get("at"))
        except (TypeError, ValueError) as err:
            raise PlayError(400, "bad_step", "at must be a step number") from err
        if not 1 <= at <= int(meta.get("stepCount") or 0):
            raise PlayError(400, "bad_step", f"step {at} does not exist (1..{meta.get('stepCount')})")
        tool_result, prompt = body.get("toolResult"), body.get("systemPrompt")
        if (tool_result is None) == (prompt is None):
            raise PlayError(400, "bad_change", "send exactly one change: toolResult or systemPrompt")
        if prompt is not None and not isinstance(prompt, str):
            raise PlayError(400, "bad_change", "systemPrompt must be text")
        if len(json.dumps(tool_result if tool_result is not None else prompt)) > MAX_EDIT:
            raise PlayError(400, "too_large", f"the change must be under {MAX_EDIT} characters")
    if action == "bisect":
        if meta.get("projectId") != PLAYGROUND_PROJECT:
            raise PlayError(400, "not_playground", "bisect runs on playground runs; ask Fog Mode a question first")
        if meta.get("verdict") is not False:
            raise PlayError(400, "nothing_to_find", "this run passes its checks, so there is no failure to explain")
        if meta.get("bisectStatus") == "running":
            return {"status": "running"}
    return None


def start_bisect(body: dict[str, Any], context: Any) -> dict[str, Any]:
    run_id = str(body.get("runId") or "")
    meta = _meta(run_id)
    run_stub = {"runId": run_id, "createdAt": meta["createdAt"]}
    _set_meta(run_stub, PLAYGROUND_PROJECT, bisectStatus="running")
    payload = {"action": "bisect", "runId": run_id}
    if os.environ.get("ATM_PLAY_INLINE_BISECT") == "1" or context is None:  # tests
        handler(payload, None)
    else:
        import boto3

        boto3.client("lambda").invoke(
            FunctionName=context.function_name, InvocationType="Event", Payload=json.dumps(payload).encode("utf-8")
        )
    return {"status": "running"}


ROUTES = {"/v1/play/ask": "ask", "/v1/play/replay": "replay", "/v1/play/fork": "fork", "/v1/play/bisect": "bisect"}


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    # Async bisect job (invoked by ourselves)
    if event.get("action") == "bisect":
        root = Path(tempfile.mkdtemp(prefix="atm-"))
        try:
            return bisect(event, root)
        except Exception as err:  # noqa: BLE001
            logger.exception("bisect failed")
            try:
                meta = _meta(event["runId"])
                _set_meta({"runId": event["runId"], "createdAt": meta["createdAt"]}, PLAYGROUND_PROJECT,
                          bisectStatus="failed", bisectError=str(err)[:300])
            except Exception:  # noqa: BLE001
                pass
            return {"status": "failed"}
        finally:
            shutil.rmtree(root, ignore_errors=True)

    path = event.get("rawPath", "")
    method = event.get("requestContext", {}).get("http", {}).get("method", "")
    ip = event.get("requestContext", {}).get("http", {}).get("sourceIp", "unknown")
    if method == "GET" and path == "/v1/play/quota":
        try:
            return _response(200, quota_left(ip))
        except Exception:  # noqa: BLE001
            logger.exception("quota lookup failed")
            return _response(500, {"error": {"code": "internal", "message": "internal error"}})
    action = ROUTES.get(path)
    if method != "POST" or not action:
        return _response(404, {"error": {"code": "no_route", "message": f"{method} {path} is not a route"}})
    root = Path(tempfile.mkdtemp(prefix="atm-"))
    try:
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            import base64

            raw = base64.b64decode(raw).decode("utf-8")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as err:
            raise PlayError(400, "bad_json", "body is not JSON") from err
        if not isinstance(body, dict):
            raise PlayError(400, "bad_body", "body must be a JSON object")
        early = precheck(action, body)
        if early is not None:
            return _response(202, early)
        _charge(action, ip)
        request_id = uuid.uuid4().hex[:8]
        logger.info("play %s request=%s", action, request_id)
        if action == "bisect":
            return _response(202, start_bisect(body, context))
        result = {"ask": ask, "replay": replay, "fork": fork}[action](body, root)
        return _response(200, result)
    except PlayError as err:
        return _response(err.status, {"error": {"code": err.code, "message": err.message}})
    except ClientError as err:
        code = err.response.get("Error", {}).get("Code", "")
        logger.exception("AWS error in %s", action)
        if code in ("AccessDeniedException", "ValidationException", "ThrottlingException"):
            return _response(503, {"error": {"code": "model_unavailable", "message": "the model is unavailable right now; please try again"}})
        return _response(500, {"error": {"code": "internal", "message": "internal error"}})
    except Exception:  # noqa: BLE001
        logger.exception("playground %s failed", action)
        return _response(500, {"error": {"code": "internal", "message": "internal error"}})
    finally:
        shutil.rmtree(root, ignore_errors=True)
