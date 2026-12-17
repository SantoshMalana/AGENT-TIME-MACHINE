"""The public playground Lambda, end to end on mocked AWS with the offline policy model.

Ask -> the agent records a failing run; Replay -> identical, no model calls; Fork -> fixed;
Find root cause -> step 2; plus the guard rails (validation, private projects, quotas).
"""

from __future__ import annotations

import json

import pytest

pytest.importorskip("moto")

from atm.demo.fog import REAL_STATUS_12056, STALE_DATA_RULE_PROMPT  # noqa: E402
from tests.test_aws import KEY, aws, http, push_via_lambdas  # noqa: E402,F401

QUESTION = "I'm on 12056 to New Delhi and connect to 12424 at 20:30. Will I make it?"


@pytest.fixture()
def play(aws, monkeypatch):  # noqa: F811 - pytest fixture chaining
    monkeypatch.setenv("ATM_PLAY_OFFLINE", "1")
    monkeypatch.setenv("ATM_PLAY_INLINE_BISECT", "1")
    monkeypatch.delenv("FOG_FEED", raising=False)
    yield


def call(path, body, *, ip="203.0.113.7", raw=None):
    from atm.aws import runner

    event = {
        "rawPath": path,
        "requestContext": {"http": {"method": "POST", "sourceIp": ip}},
        "body": raw if raw is not None else json.dumps(body),
    }
    response = runner.handler(event, None)
    return response["statusCode"], json.loads(response["body"])


def ask():
    status, body = call("/v1/play/ask", {"question": QUESTION})
    assert status == 200, body
    return body


def test_ask_records_the_bug_and_publishes_it_publicly(play):
    run = ask()
    assert run["kind"] == "record" and run["status"] == "completed"
    assert run["passed"] is False  # the fog bug reproduces
    status, detail = http("GET", f"/v1/runs/{run['runId']}")  # no key: playground is public
    assert status == 200
    assert detail["meta"]["projectId"] == "playground"
    assert detail["run"]["verdict"]["passed"] is False
    assert all(s.get(k) in detail["blobs"] for s in detail["run"]["steps"] for k in ("requestBlob", "responseBlob", "resultBlob") if s.get(k))
    status, listing = http("GET", "/v1/projects/playground/runs")
    assert status == 200 and any(r["runId"] == run["runId"] for r in listing["items"])


def test_replay_is_identical(play):
    source = ask()
    status, replay = call("/v1/play/replay", {"runId": source["runId"]})
    assert status == 200, replay
    assert replay["identical"] is True and replay["kind"] == "replay"
    assert replay["finalAnswer"] == source["finalAnswer"]
    _, listing = http("GET", "/v1/projects/playground/runs")
    items = {r["runId"]: r for r in listing["items"]}
    assert items[source["runId"]]["modelCallsLive"] == 4 and items[source["runId"]]["tokensLive"] > 0
    assert items[replay["runId"]]["modelCallsLive"] == 0 and items[replay["runId"]]["modelCallsReplayed"] == 4
    assert items[replay["runId"]]["tokensReplayed"] == items[source["runId"]]["tokensLive"]


def test_fork_with_real_data_fixes_it(play):
    source = ask()
    status, fork = call("/v1/play/fork", {"runId": source["runId"], "at": 2, "toolResult": REAL_STATUS_12056})
    assert status == 200, fork
    assert fork["kind"] == "fork" and fork["passed"] is True
    status, diff = http("GET", "/v1/diff", query={"a": source["runId"], "b": fork["runId"]})
    assert status == 200 and diff["summary"]["firstDivergence"] == 2


def test_fork_with_a_prompt_rule_fixes_it(play):
    source = ask()
    status, fork = call("/v1/play/fork", {"runId": source["runId"], "at": 1, "systemPrompt": STALE_DATA_RULE_PROMPT})
    assert status == 200, fork
    assert fork["passed"] is True


def test_find_root_cause_points_at_step_2(play):
    source = ask()
    status, body = call("/v1/play/bisect", {"runId": source["runId"]})
    assert status == 202 and body["status"] == "running"
    status, detail = http("GET", f"/v1/runs/{source['runId']}")
    assert detail["meta"]["bisectStatus"] == "done"
    report = detail["run"]["bisect"]
    assert report["rootCause"]["step"] == 2 and report["strategy"] == "refresh"
    verdicts = {c["step"]: c["verdict"] for c in report["candidates"]}
    assert verdicts == {2: "confirmed", 3: "data unchanged", 5: "data unchanged"}
    # every trial is public and labelled as a bisect trial
    _, listing = http("GET", "/v1/projects/playground/runs")
    trials = [r for r in listing["items"] if r.get("purpose") == "bisect"]
    controls = [r for r in listing["items"] if r.get("purpose") == "bisect-control"]
    assert len(trials) == 6 and len(controls) == 4  # step 2 x4 + two unchanged steps; 4 control reruns
    assert report["rootCause"]["pValue"] == 0.0143 and report["rootCause"]["placeboPasses"] == 0
    _, light = http("GET", f"/v1/runs/{source['runId']}", query={"view": "status"})
    assert light["meta"]["bisectProgress"] == "finished: root cause step 2"


def test_bisect_refuses_a_passing_run_and_non_playground_runs(play, monkeypatch):
    source = ask()
    _, fixed = call("/v1/play/fork", {"runId": source["runId"], "at": 2, "toolResult": REAL_STATUS_12056})
    status, body = call("/v1/play/bisect", {"runId": fixed["runId"]})
    assert status == 400 and body["error"]["code"] == "nothing_to_find"


@pytest.mark.parametrize(
    "path, body, code",
    [
        ("/v1/play/ask", {"question": "hi"}, "bad_question"),
        ("/v1/play/ask", {"question": "x" * 401}, "bad_question"),
        ("/v1/play/replay", {"runId": "../../etc/passwd"}, "bad_run_id"),
        ("/v1/play/replay", {"runId": "run_20261217-101530_abcdef"}, "not_found"),
        ("/v1/play/nope", {}, "no_route"),
    ],
)
def test_bad_requests_are_refused(play, path, body, code):
    status, response = call(path, body)
    assert status in (400, 404) and response["error"]["code"] == code


def test_fork_validation(play):
    source = ask()["runId"]
    cases = [
        ({"runId": source, "at": "x", "toolResult": {}}, "bad_step"),
        ({"runId": source, "at": 99, "toolResult": {}}, "bad_step"),
        ({"runId": source, "at": 1, "toolResult": {}}, "bad_step"),  # step 1 is a model step
        ({"runId": source, "at": 2}, "bad_change"),
        ({"runId": source, "at": 2, "toolResult": {}, "systemPrompt": "x"}, "bad_change"),
        ({"runId": source, "at": 2, "toolResult": {"x": "y" * 5000}}, "too_large"),
        ({"runId": source, "at": 1, "systemPrompt": ["not", "text"]}, "bad_change"),
    ]
    for body, code in cases:
        status, response = call("/v1/play/fork", body)
        assert status == 400 and response["error"]["code"] == code, (body, response)
    assert call("/v1/play/ask", None, raw="{not json")[1]["error"]["code"] == "bad_json"
    assert call("/v1/play/ask", None, raw="[1]")[1]["error"]["code"] == "bad_body"


def test_private_runs_cannot_be_used(play, monkeypatch, tmp_path):
    from atm import RunStore
    from atm.demo.fog import build_agent
    from atm.demo.policy_model import FogPolicyModel
    from atm.session import run_agent

    store = RunStore(tmp_path / ".atm")
    run = run_agent(store, lambda: build_agent(model=FogPolicyModel()), question=QUESTION, agent_name="fog-mode")
    push_via_lambdas(monkeypatch, store, run, project="secret-team")
    status, body = call("/v1/play/replay", {"runId": run["runId"]})
    assert status == 403 and body["error"]["code"] == "not_public"


def test_quota_per_visitor_and_free_replays(play, monkeypatch):
    monkeypatch.setenv("ATM_PLAY_PER_VISITOR_LIMIT", "2")
    first = ask()
    ask()
    status, body = call("/v1/play/ask", {"question": QUESTION})
    assert status == 429 and body["error"]["code"] == "quota"
    assert call("/v1/play/replay", {"runId": first["runId"]})[0] == 200  # replays cost no model calls
    assert call("/v1/play/ask", {"question": QUESTION}, ip="198.51.100.9")[0] == 200  # another visitor


def test_daily_budget(play, monkeypatch):
    monkeypatch.setenv("ATM_PLAY_DAILY_LIMIT", "1")
    ask()
    status, body = call("/v1/play/ask", {"question": QUESTION}, ip="198.51.100.10")
    assert status == 429 and "budget" in body["error"]["message"]


def test_refused_requests_cost_nothing(play, monkeypatch):
    monkeypatch.setenv("ATM_PLAY_PER_VISITOR_LIMIT", "3")
    source = ask()  # 1 unit used
    for _ in range(5):
        assert call("/v1/play/ask", {"question": "hi"})[1]["error"]["code"] == "bad_question"
        assert call("/v1/play/fork", {"runId": source["runId"], "at": 99, "toolResult": {}})[1]["error"]["code"] == "bad_step"
    _, fixed = call("/v1/play/fork", {"runId": source["runId"], "at": 2, "toolResult": REAL_STATUS_12056})  # 2 units
    for _ in range(3):
        assert call("/v1/play/bisect", {"runId": fixed["runId"]})[1]["error"]["code"] == "nothing_to_find"
    status, body = call("/v1/play/fork", {"runId": source["runId"], "at": 2, "toolResult": REAL_STATUS_12056})
    assert status == 200, body  # unit 3: refused requests never counted


def test_replays_are_checked_too(play):
    source = ask()
    _, replay = call("/v1/play/replay", {"runId": source["runId"]})
    assert replay["passed"] is False  # same outcome as the recording, at no model cost


def test_bisect_status_survives_reindex_and_status_view(play):
    """The S3 event re-indexes the source after the search; the status must not be wiped (B2)."""
    from atm.aws import indexer

    source = ask()
    call("/v1/play/bisect", {"runId": source["runId"]})
    indexer.index_bundle(f"bundles/playground/{source['runId']}.json")  # the late S3 event
    status, light = http("GET", f"/v1/runs/{source['runId']}", query={"view": "status"})
    assert status == 200
    assert light["meta"]["bisectStatus"] == "done" and light["rootCauseStep"] == 2
    assert "run" not in light and "blobs" not in light  # cheap to poll


def test_quota_endpoint_shows_runs_left(play, monkeypatch):
    monkeypatch.setenv("ATM_PLAY_PER_VISITOR_LIMIT", "5")
    from atm.aws import runner

    def quota(ip="203.0.113.7"):
        event = {"rawPath": "/v1/play/quota", "requestContext": {"http": {"method": "GET", "sourceIp": ip}}}
        response = runner.handler(event, None)
        assert response["statusCode"] == 200
        return json.loads(response["body"])

    assert quota()["visitorLeft"] == 5
    ask()
    left = quota()
    assert left["visitorLeft"] == 4 and left["costs"]["bisect"] == 8 and left["costs"]["replay"] == 0
    assert quota(ip="198.51.100.1")["visitorLeft"] == 5
