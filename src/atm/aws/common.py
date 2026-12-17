"""Shared helpers for the Lambdas: clients, keys, JSON <-> DynamoDB conversion."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from decimal import Decimal
from functools import lru_cache
from typing import Any

import boto3

BUNDLE_PREFIX = "bundles/"
BLOB_PREFIX = "blobs/"
MAX_ANSWER_CHARS = 2000


def bucket_name() -> str:
    return os.environ["ATM_BUCKET"]


def table_name() -> str:
    return os.environ["ATM_TABLE"]


PLAYGROUND_PROJECT = "playground"


def public_project() -> str:
    return os.environ.get("ATM_PUBLIC_PROJECT", "demo")


def public_projects() -> set[str]:
    """Projects anyone can read: the featured demo and the playground (runs judges create)."""
    raw = os.environ.get("ATM_PUBLIC_PROJECTS") or f"{public_project()},{PLAYGROUND_PROJECT}"
    return {p.strip() for p in raw.split(",") if p.strip()}


@lru_cache(maxsize=1)
def s3():
    return boto3.client("s3")


@lru_cache(maxsize=1)
def table():
    return boto3.resource("dynamodb").Table(table_name())


def bundle_key(project_id: str, run_id: str) -> str:
    return f"{BUNDLE_PREFIX}{project_id}/{run_id}.json"


def blob_key(digest: str) -> str:
    return f"{BLOB_PREFIX}{digest}.json"


def run_pk(project_id: str) -> str:
    return f"PROJECT#{project_id}"


def run_sk(created_at: str, run_id: str) -> str:
    return f"RUN#{created_at}#{run_id}"


def step_pk(run_id: str) -> str:
    return f"RUN#{run_id}"


def step_sk(n: int) -> str:
    return f"STEP#{n:04d}"


def to_dynamo(obj: Any) -> Any:
    """DynamoDB needs Decimal, not float."""
    return json.loads(json.dumps(obj), parse_float=Decimal)


def from_dynamo(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    if isinstance(obj, dict):
        return {k: from_dynamo(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [from_dynamo(v) for v in obj]
    return obj


def key_is_valid(presented: str | None) -> bool:
    """Compare the presented API key's SHA-256 with the hash configured at deploy time."""
    expected = os.environ.get("ATM_API_KEY_HASH", "")
    if not presented or not expected:
        return False
    digest = hashlib.sha256(presented.encode("utf-8")).hexdigest()
    return hmac.compare_digest(digest, expected)


def read_json(key: str) -> Any:
    body = s3().get_object(Bucket=bucket_name(), Key=key)["Body"].read()
    return json.loads(body)
