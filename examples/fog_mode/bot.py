"""Fog Mode: a winter travel agent with a planted bug, used to demo Agent Time Machine.

Story: Rahul is going home for the holidays on two trains. It is a foggy night in Delhi.
He asks Fog Mode whether he will make his connection at New Delhi.

The planted bug (the "hard part" from the Winter Hacks brief: patchy train updates):
during fog the status feed for train 12056 goes quiet, and our feed adapter fills the gaps
with defaults - delay 0, status "" - while the real train is 95 minutes late. The agent
trusts the stale data and tells Rahul he will make it. He would miss his train.

All railway data here is simulated for the demo.

Run it:
    python examples/fog_mode/bot.py                      # plain run (recorded)
    atm record -- python examples/fog_mode/bot.py         # via the CLI
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# Allow running from a source checkout without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from strands import Agent, tool  # noqa: E402
from strands.tools.executors import SequentialToolExecutor  # noqa: E402

from atm import TimeMachine  # noqa: E402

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
    print(f"\n[SMS SENT to Rahul] {message}\n")
    return {"sent": True}


# ---- agent ----------------------------------------------------------------------------------


def build_agent(model=None, system_prompt: str = SYSTEM_PROMPT) -> Agent:
    if model is None:
        from strands.models import BedrockModel

        model = BedrockModel(model_id=os.environ.get("ATM_DEMO_MODEL", DEFAULT_MODEL_ID), temperature=0)
    return Agent(
        model=model,
        tools=[get_train_status, get_transfer_time, find_next_train, send_alert],
        system_prompt=system_prompt,
        tool_executor=SequentialToolExecutor(),
        callback_handler=None,
    )


def clean_answer(text: str) -> str:
    """Nova includes <thinking>...</thinking>; hide it from the traveller."""
    return re.sub(r"<thinking>.*?</thinking>", "", text, flags=re.DOTALL).strip()


def main() -> None:
    question = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_QUESTION
    agent = build_agent()
    TimeMachine.attach(agent, read_only=READ_ONLY_TOOLS, name="fog-mode")
    result = agent(question)
    print(clean_answer(str(result)))


if __name__ == "__main__":
    main()
