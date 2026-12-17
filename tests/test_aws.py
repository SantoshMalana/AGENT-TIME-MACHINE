"""The cloud side, end to end against mocked S3 and DynamoDB (moto): push -> index -> read -> diff."""

from __future__ import annotations

import hashlib
import json
import urllib.parse

import boto3
import pytest

moto = pytest.importorskip("moto")

from atm import ForkSpec, RunStore  # noqa: E402
from tests.test_fork_diff import AFTER_FORK_SCRIPT, REAL_STATUS, fork_bot  # noqa: E402
from tests.test_record_replay import run_bot  # noqa: E402

KEY = "atm_test_key_123"
BUCKET = "atm-data-test"
TABLE = "atm-main-test"


@pytest.fixture()
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("ATM_BUCKET", BUCKET)
    monkeypatch.setenv("ATM_TABLE", TABLE)
    monkeypatch.setenv("ATM_PUBLIC_PROJECT", "demo")
    monkeypatch.setenv("ATM_API_KEY_HASH", hashlib.sha256(KEY.encode()).hexdigest())
    with moto.mock_aws():
        from atm.aws import common

        common.s3.cache_clear()
        common.table.cache_clear()
        boto3.client("s3").create_bucket(Bucket=BUCKET)
        boto3.client("dynamodb").create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "GSI1PK", "GSI1SK")],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI1",
                    "KeySchema": [{"AttributeName": "GSI1PK", "KeyType": "HASH"}, {"AttributeName": "GSI1SK", "KeyType": "RANGE"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        )
        yield
        common.s3.cache_clear()
        common.table.cache_clear()


def http(method, path, *, body=None, key=None, query=None):
    from atm.aws import api

    event = {
        "requestContext": {"http": {"method": method}},
        "rawPath": path,
        "headers": {"x-atm-key": key} if key else {},
        "queryStringParameters": query,
        "body": json.dumps(body) if body is not None else None,
    }
    response = api.handler(event)
    return response["statusCode"], json.loads(response["body"])


def push_via_lambdas(monkeypatch, store, run, project="demo"):
    """Run atm.cloud.push_run, routing HTTP to the API Lambda and presigned PUTs to S3 + indexer."""
    from atm import cloud
    from atm.aws import indexer

    def fake_request(method, url, *, body=None, headers=None):
        path = urllib.parse.urlparse(url).path
        status, payload = http(method, path, body=json.loads(body), key=(headers or {}).get("x-atm-key"))
        assert status == 200, payload
        return payload

    def fake_put(url, text):
        parsed = urllib.parse.urlparse(url)
        key = parsed.path.lstrip("/")
        if not parsed.hostname.startswith(BUCKET):  # path-style URL: /<bucket>/<key>
            key = key.split("/", 1)[1]
        key = urllib.parse.unquote(key)
        boto3.client("s3").put_object(Bucket=BUCKET, Key=key, Body=text.encode())
        if key.startswith("bundles/"):
            indexer.handler({"Records": [{"s3": {"object": {"key": key}}}]})

    monkeypatch.setattr(cloud, "_request", fake_request)
    monkeypatch.setattr(cloud, "_put_json", fake_put)
    return cloud.push_run(store, run, {"api": "https://api.example", "key": KEY, "project": project})


@pytest.fixture()
def store(tmp_path):
    return RunStore(tmp_path / ".atm")


def test_push_index_list_detail_and_diff(aws, monkeypatch, store):
    source, _, _ = run_bot(store, "record")
    fork, _ = fork_bot(store, source["runId"], ForkSpec(at=2, tool_result=REAL_STATUS), AFTER_FORK_SCRIPT)

    first = push_via_lambdas(monkeypatch, store, source)
    second = push_via_lambdas(monkeypatch, store, fork)
    assert first["uploaded"] > 0
    assert second["alreadyStored"] > 0  # the fork reuses the parent's payloads (content-addressed)

    status, page = http("GET", "/v1/projects/demo/runs")  # public project: no key needed
    assert status == 200
    assert [r["runId"] for r in page["items"]] == [fork["runId"], source["runId"]]  # newest first
    assert page["items"][0]["forkStep"] == 2

    status, detail = http("GET", f"/v1/runs/{fork['runId']}")
    assert status == 200
    assert len(detail["run"]["steps"]) == len(fork["steps"])
    assert all(s["resultBlob"] in detail["blobs"] for s in detail["run"]["steps"] if s["type"] == "tool")

    status, diff = http("GET", "/v1/diff", query={"a": source["runId"], "b": fork["runId"]})
    assert status == 200
    assert diff["summary"]["firstDivergence"] == 2
    assert next(r for r in diff["rows"] if r["first"])["b"] == 2


def test_indexing_twice_is_idempotent(aws, monkeypatch, store):
    from atm.aws import indexer

    source, _, _ = run_bot(store, "record")
    push_via_lambdas(monkeypatch, store, source)
    count = boto3.client("dynamodb").scan(TableName=TABLE, Select="COUNT")["Count"]
    key = f"bundles/demo/{source['runId']}.json"
    indexer.handler({"Records": [{"s3": {"object": {"key": key}}}]})  # duplicate S3 event
    assert boto3.client("dynamodb").scan(TableName=TABLE, Select="COUNT")["Count"] == count
    assert count == 1 + len(source["steps"])


def test_auth_rules(aws, monkeypatch, store):
    status, body = http("POST", "/v1/runs", body={"projectId": "demo", "runId": "run_20261217-101530_a1b2c3", "blobs": []})
    assert status == 401  # no key, no writes

    source, _, _ = run_bot(store, "record")
    push_via_lambdas(monkeypatch, store, source, project="private-team")
    assert http("GET", "/v1/projects/private-team/runs")[0] == 401
    assert http("GET", f"/v1/runs/{source['runId']}")[0] == 401
    assert http("GET", f"/v1/runs/{source['runId']}", key=KEY)[0] == 200
    assert http("GET", "/v1/runs/not-a-run")[0] == 400
    assert http("GET", "/v1/nope")[0] == 404


def test_paging_with_cursor_returns_every_run_once(aws, monkeypatch, store):
    source, _, _ = run_bot(store, "record")
    replay1, _, _ = run_bot(store, "replay", source=source["runId"], script=[])
    replay2, _, _ = run_bot(store, "replay", source=source["runId"], script=[])
    for r in (source, replay1, replay2):
        push_via_lambdas(monkeypatch, store, r)

    status, page1 = http("GET", "/v1/projects/demo/runs", query={"limit": "2"})
    assert status == 200 and len(page1["items"]) == 2 and page1["nextCursor"]
    status, page2 = http("GET", "/v1/projects/demo/runs", query={"limit": "2", "cursor": page1["nextCursor"]})
    assert status == 200 and len(page2["items"]) == 1 and page2["nextCursor"] is None
    seen = [r["runId"] for r in page1["items"] + page2["items"]]
    assert sorted(seen) == sorted([source["runId"], replay1["runId"], replay2["runId"]])

    # a cursor from one project cannot be used to read another
    status, _ = http("GET", "/v1/projects/other/runs", query={"cursor": page1["nextCursor"]}, key=KEY)
    assert status == 400


def test_indexer_skips_a_malformed_bundle(aws):
    from atm.aws import indexer

    boto3.client("s3").put_object(Bucket=BUCKET, Key="bundles/demo/run_20261217-101530_a1b2c3.json", Body=b"{not json")
    result = indexer.handler({"Records": [{"s3": {"object": {"key": "bundles/demo/run_20261217-101530_a1b2c3.json"}}}]})
    assert result["results"][0]["reason"] == "malformed bundle"
    assert boto3.client("dynamodb").scan(TableName=TABLE, Select="COUNT")["Count"] == 0


def test_bad_query_parameters_return_400_not_500(aws):
    assert http("GET", "/v1/projects/demo/runs", query={"limit": "lots"})[0] == 400
    assert http("GET", "/v1/projects/demo/runs", query={"cursor": "!!!not-base64!!!"})[0] == 400
    status, body = http("GET", "/v1/diff", query={"a": "run_20261217-101530_a1b2c3"})
    assert status == 400 and body["error"]["code"] == "missing_runs"
    status, body = http("POST", "/v1/runs", key=KEY, body={"projectId": "Demo!", "runId": "x", "blobs": []})
    assert status == 400
    status, body = http("POST", "/v1/runs", key=KEY, body={"projectId": "demo", "runId": "run_20261217-101530_a1b2c3", "blobs": ["nothex"]})
    assert status == 400 and body["error"]["code"] == "bad_blobs"


def test_pull_downloads_a_public_run_that_then_replays_offline(aws, monkeypatch, tmp_path):
    from atm import cloud

    store = RunStore(tmp_path / "laptop")
    run, _, _ = run_bot(store, "record")
    push_via_lambdas(monkeypatch, store, run, project="demo")

    def fake_request(method, url, *, body=None, headers=None):
        parsed = urllib.parse.urlparse(url)
        query = dict(urllib.parse.parse_qsl(parsed.query)) or None
        status, payload = http(method, parsed.path, key=(headers or {}).get("x-atm-key"), query=query)
        assert status == 200, payload
        return payload

    monkeypatch.setattr(cloud, "_request", fake_request)
    monkeypatch.setattr(cloud, "CONFIG_PATH", tmp_path / "no-config.json")  # a stranger: no key
    other = RunStore(tmp_path / "someone-else")
    ids = [r["runId"] for r in cloud.list_project_runs("demo", api="https://api.example")]
    assert run["runId"] in ids
    pulled = cloud.pull_run(other, run["runId"], api="https://api.example")
    assert pulled["runId"] == run["runId"] and "projectId" not in pulled
    replay, model, _ = run_bot(other, "replay", source=run["runId"])
    assert replay["status"] == "completed" and model.calls == 0
