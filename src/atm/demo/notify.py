"""Real notifications for the demo agents, through Amazon SNS.

Set ATM_ALERT_TOPIC_ARN to an SNS topic (the SAM stack creates one) and the demo agents' side
effects become real: Fog Mode's SMS alert and Blanket Run's truck dispatch each publish one
message, which reaches every subscriber (an email address, a phone). Without the variable they
are printed instead, which is what the public playground does.

This is what makes side-effect safety visible: recording a run sends one message, replaying it
any number of times sends none, and forks simulate it.
"""

from __future__ import annotations

import os
from typing import Any

# Every notification really sent by this process (tests and `atm demo` count them).
SENT: list[dict[str, Any]] = []


def notify(subject: str, message: str) -> dict[str, Any]:
    topic = os.environ.get("ATM_ALERT_TOPIC_ARN", "").strip()
    if topic:
        import boto3

        response = boto3.client("sns").publish(TopicArn=topic, Subject=subject[:100], Message=message)
        SENT.append({"subject": subject, "message": message, "channel": "sns", "messageId": response["MessageId"]})
        return {"sent": True, "via": "Amazon SNS"}
    print(f"\n[{subject}] {message}\n")
    SENT.append({"subject": subject, "message": message, "channel": "console"})
    return {"sent": True}
