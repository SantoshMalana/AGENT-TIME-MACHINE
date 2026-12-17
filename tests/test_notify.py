"""Real side effects through Amazon SNS: the recording sends one, replays and forks send none."""

from __future__ import annotations

import pytest

moto = pytest.importorskip("moto")

import boto3  # noqa: E402

from atm import ForkSpec, RunStore  # noqa: E402
from atm.demo import fog, notify  # noqa: E402
from atm.demo.policy_model import FogPolicyModel  # noqa: E402
from atm.session import run_agent  # noqa: E402


@pytest.fixture()
def sns(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("FOG_FEED", raising=False)
    with moto.mock_aws():
        arn = boto3.client("sns").create_topic(Name="atm-alerts")["TopicArn"]
        monkeypatch.setenv("ATM_ALERT_TOPIC_ARN", arn)
        notify.SENT.clear()
        yield arn
        notify.SENT.clear()


def published() -> int:
    from moto.sns.models import sns_backends

    backend = sns_backends["123456789012"]["us-east-1"]
    return sum(len(t.sent_notifications) for t in backend.topics.values())


def test_record_publishes_once_replays_and_forks_never(sns, tmp_path):
    store = RunStore(tmp_path / ".atm")

    def go(**kw):
        return run_agent(store, lambda: fog.build_agent(model=FogPolicyModel()), read_only=fog.READ_ONLY_TOOLS, agent_name="fog-mode", **kw)

    source = go(question=fog.DEFAULT_QUESTION)
    assert published() == 1 and notify.SENT[-1]["channel"] == "sns"
    alert = next(s for s in source["steps"] if s["type"] == "tool" and s["name"] == "send_alert")
    assert store.get_blob(alert["resultBlob"])["content"][0]["text"] == '{"sent": true, "via": "Amazon SNS"}'

    for _ in range(3):
        replay = go(mode="replay", source=source["runId"])
        assert replay["status"] == "completed"
    assert published() == 1  # three replays, zero new messages

    fork = go(mode="fork", source=source["runId"], fork=ForkSpec(at=2, tool_result=fog.REAL_STATUS_12056))
    assert published() == 1  # the fork's alert is simulated
    assert any(s.get("origin") == "simulated" for s in fork["steps"] if s["type"] == "tool")


def test_without_a_topic_alerts_are_printed(monkeypatch, capsys):
    monkeypatch.delenv("ATM_ALERT_TOPIC_ARN", raising=False)
    notify.SENT.clear()
    assert notify.notify("SMS SENT to Rahul", "hello") == {"sent": True}
    assert "[SMS SENT to Rahul] hello" in capsys.readouterr().out
    assert notify.SENT[-1]["channel"] == "console"
