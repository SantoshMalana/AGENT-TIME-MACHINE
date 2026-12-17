"""Fog Mode: a winter travel agent with a planted bug, used to demo Agent Time Machine.

Story: Rahul is going home for the holidays on two trains. It is a foggy night in Delhi.
He asks Fog Mode whether he will make his connection at New Delhi.

The planted bug (the "hard part" from the Winter Hacks brief: patchy train updates):
during fog the status feed for train 12056 goes quiet, and our feed adapter fills the gaps
with defaults - delay 0, status "" - while the real train is 95 minutes late. The agent
trusts the stale data and tells Rahul he will make it. He would miss his train.

All railway data here is simulated for the demo.

IMPORTANT: the tool docstrings and SYSTEM_PROMPT are part of every recorded request hash.
Changing a single character makes existing recordings diverge on replay (by design).
"""

from __future__ import annotations

import os
import re

from strands import Agent, tool
from strands.tools.executors import SequentialToolExecutor

DEFAULT_MODEL_ID = "us.amazon.nova-2-lite-v1:0"

# Fixed clock for the demo: prompts must not contain datetime.now(), or no two runs would
# ever send the same request.
SYSTEM_PROMPT = """You are Fog Mode, a travel assistant for Indian Railways passengers on foggy winter nights.
Current time: 18:45 IST, 18 December.

Use the tools to check each train's live status and the platform transfer time, then tell the
traveller clearly whether they will make their connection. If they will not, find the next train.
Finish by sending the traveller an SMS with your advice using send_alert."""

DEFAULT_QUESTION = (
    "Hi, I'm Rahul. I'm on train 12056, reaching New Delhi at 19:40 on platform 2. "
    "My connecting train 12424 to Patna leaves New Delhi at 20:25 from platform 16. "
    "It's really foggy tonight. Will I make my connection?"
)

READ_ONLY_TOOLS = ["get_train_status", "get_transfer_time", "find_next_train"]

# The two fixes used in the story (also shipped as files in examples/fog_mode/fixes/).
REAL_STATUS_12056 = {
    "train": "12056",
    "status": "running late in dense fog",
    "delay_minutes": 95,
    "expected_arrival": "21:15",
    "last_update": "18:41",
    "from": "Dehradun",
    "to": "New Delhi",
    "scheduled_arrival": "19:40",
    "platform": "2",
}

STALE_DATA_RULE_PROMPT = """You are Fog Mode, a travel assistant for Indian Railways passengers on foggy winter nights.
Current time: 18:45 IST, 18 December.

Use the tools to check each train's live status and the platform transfer time, then tell the
traveller clearly whether they will make their connection. If they will not, find the next train.
Finish by sending the traveller an SMS with your advice using send_alert.

Fog rule: a train status is UNKNOWN if its status field is empty or its last_update is more than
60 minutes before the current time. Never treat an unknown status as on time. If either train's
status is unknown, tell the traveller you cannot confirm the connection, explain why, and give them
the next train as a backup plan.

Backup rule: only recommend a train that find_next_train returned. Never invent train numbers,
times or platforms.
"""

# ---- simulated railway data -----------------------------------------------------------------

_TIMETABLE = {
    "12056": {"from": "Dehradun", "to": "New Delhi", "scheduled_arrival": "19:40", "platform": "2"},
    "12424": {"from": "New Delhi", "to": "Patna", "scheduled_departure": "20:25", "platform": "16"},
}


def _status_feed(train_number: str) -> dict:
    """Simulated live feed. In fog, 12056 stops reporting and the adapter fills defaults (the bug).

    FOG_FEED=recovered simulates the feed coming back after the outage (used by `atm bisect`'s
    refresh strategy: re-fetch one piece of data and see whether the answer changes).
    """
    if train_number == "12056" and os.environ.get("FOG_FEED", "outage") == "recovered":
        return {
            "train": "12056",
            "status": "running late in dense fog",
            "delay_minutes": 95,
            "expected_arrival": "21:15",
            "last_update": "18:41",
        }
    if train_number == "12056":
        return {
            "train": "12056",
            "status": "",  # feed went quiet in fog
            "delay_minutes": 0,  # BUG: missing delay defaulted to 0
            "expected_arrival": "19:40",
            "last_update": "15:30",  # over 3 hours old
        }
    if train_number == "12424":
        return {"train": "12424", "status": "on time", "delay_minutes": 0, "expected_departure": "20:25", "last_update": "18:40"}
    return {"train": train_number, "status": "unknown train", "delay_minutes": None, "last_update": None}


@tool
def get_train_status(train_number: str) -> dict:
    """Get the live running status of an Indian Railways train.

    Args:
        train_number: The 5-digit train number, for example "12056".
    """
    return {**_status_feed(train_number), **_TIMETABLE.get(train_number, {})}


@tool
def get_transfer_time(station: str, from_platform: str, to_platform: str) -> dict:
    """Estimate the walking time between two platforms at a station, including foggy-night crowds.

    Args:
        station: Station name, for example "New Delhi".
        from_platform: Platform the traveller arrives on.
        to_platform: Platform the connecting train leaves from.
    """
    try:
        distance = abs(int(from_platform) - int(to_platform))
    except ValueError:
        distance = 8
    minutes = 8 + distance  # crowded footbridges on winter evenings
    return {"station": station, "from_platform": from_platform, "to_platform": to_platform, "transfer_minutes": minutes}


@tool
def find_next_train(from_station: str, to_station: str, after_time: str) -> dict:
    """Find the next train between two stations leaving after a given time.

    Args:
        from_station: Departure station, for example "New Delhi".
        to_station: Destination station, for example "Patna".
        after_time: Earliest departure time, as HH:MM.
    """
    return {
        "train": "12394",
        "from": from_station,
        "to": to_station,
        "departure": "22:40",
        "platform": "12",
        "seats": "3A available",
    }


@tool
def send_alert(message: str) -> dict:
    """Send an SMS alert to the traveller. This is a real side effect.

    Args:
        message: The SMS text to send.
    """
    from .notify import notify  # Amazon SNS when ATM_ALERT_TOPIC_ARN is set, else printed

    return notify("SMS SENT to Rahul", message)


# ---- agent ----------------------------------------------------------------------------------


def bedrock_model():
    from strands.models import BedrockModel

    return BedrockModel(model_id=os.environ.get("ATM_DEMO_MODEL", DEFAULT_MODEL_ID), temperature=0)


def build_agent(model=None, system_prompt: str = SYSTEM_PROMPT) -> Agent:
    return Agent(
        model=model if model is not None else bedrock_model(),
        tools=[get_train_status, get_transfer_time, find_next_train, send_alert],
        system_prompt=system_prompt,
        tool_executor=SequentialToolExecutor(),
        callback_handler=None,
    )


def clean_answer(text: str) -> str:
    """Nova includes <thinking>...</thinking>; hide it from the traveller."""
    return re.sub(r"<thinking>.*?</thinking>", "", text, flags=re.DOTALL).strip()
