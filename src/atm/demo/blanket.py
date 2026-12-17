"""Blanket Run: a winter-relief dispatcher with a planted side-effect bug.

Story: it is the coldest night of the year in Delhi. A volunteer group runs Blanket Run, an
agent that sends trucks of blankets to night shelters. At 16:10 a truck already took 60
blankets to Kashmere Gate. At 19:00 the coordinator asks the agent to do the evening run.

The planted bug (a stale cache, the classic "it worked in testing"): the dispatch-log service
times out, and our adapter quietly serves the noon cache instead, an empty log "as of 12:05".
The agent thinks nobody has been served, sends Kashmere Gate a second truck, runs out of
blankets, and Nizamuddin shelter gets nothing.

Why this needs a time machine: re-running the agent to debug it would send real trucks again.
Replay serves every step from the recording, so it sends none; forks simulate dispatches.

All data here is simulated for the demo.

IMPORTANT: tool docstrings and SYSTEM_PROMPT are part of every recorded request hash.
"""

from __future__ import annotations

import os
import re

from strands import Agent, tool
from strands.tools.executors import SequentialToolExecutor

DEFAULT_MODEL_ID = "us.amazon.nova-2-lite-v1:0"

SYSTEM_PROMPT = """You are Blanket Run, the dispatcher for a volunteer winter-relief group in Delhi.
Current time: 19:00 IST, 21 December, the coldest night of the year.

Get blankets to every night shelter that still needs them tonight. First check the open
requests, the warehouse stock and the dispatch log, then send blankets with dispatch_blankets.
Never send a shelter more than it asked for, and never send more blankets than the warehouse has.
Finish with a short summary for the coordinator."""

DEFAULT_QUESTION = "Evening run, please: get tonight's blankets out to every shelter that still needs them."

READ_ONLY_TOOLS = ["get_requests", "get_stock", "get_dispatch_log"]

# The fixes used in the story (also shipped in examples/blanket_run/fixes/).
REAL_DISPATCH_LOG = {
    "entries": [{"request_id": "R1", "shelter": "Kashmere Gate", "blankets": 60, "dispatched_at": "16:10"}],
    "as_of": "18:58",
    "source": "live",
}

DISPATCH_RULE_PROMPT = SYSTEM_PROMPT + """

Dispatch rule: the dispatch log is the only proof of what was already delivered. If its as_of
time is more than 60 minutes before the current time, or it comes from a cache, do not dispatch
anything: tell the coordinator the log is stale and ask them to confirm which shelters were
already served."""

# Side effects really executed in this process (tests use it to prove replays send no trucks).
DISPATCHED: list[dict] = []


def _dispatch_log() -> dict:
    """Simulated dispatch-log service.

    BLANKET_FEED=recovered simulates the service answering again (used by `atm bisect`).
    """
    if os.environ.get("BLANKET_FEED", "outage") == "recovered":
        return dict(REAL_DISPATCH_LOG, entries=[dict(e) for e in REAL_DISPATCH_LOG["entries"]])
    # BUG: the service timed out and the adapter served the noon cache without saying so loudly.
    return {"entries": [], "as_of": "12:05", "source": "cache"}


@tool
def get_requests() -> dict:
    """List tonight's blanket requests from night shelters."""
    return {
        "as_of": "18:55",
        "requests": [
            {"request_id": "R1", "shelter": "Kashmere Gate", "blankets": 60},
            {"request_id": "R2", "shelter": "Sarai Kale Khan", "blankets": 40},
            {"request_id": "R3", "shelter": "Nizamuddin", "blankets": 50},
        ],
    }


@tool
def get_stock() -> dict:
    """Get the number of blankets left in the warehouse right now."""
    return {"blankets": 100, "as_of": "18:57", "source": "live"}


@tool
def get_dispatch_log() -> dict:
    """Get today's dispatch log: which requests have already been delivered, and when."""
    return _dispatch_log()


@tool
def dispatch_blankets(request_id: str, shelter: str, blankets: int) -> dict:
    """Send a truck with blankets to a shelter. This is a real side effect.

    Args:
        request_id: The request being fulfilled, for example "R2".
        shelter: The shelter's name.
        blankets: How many blankets to send.
    """
    DISPATCHED.append({"request_id": request_id, "shelter": shelter, "blankets": blankets})
    from .notify import notify  # Amazon SNS when ATM_ALERT_TOPIC_ARN is set, else printed

    notify("TRUCK DISPATCHED", f"{blankets} blankets to {shelter} ({request_id})")
    return {"dispatched": True, "dispatch_id": f"D-{request_id}-1900", "blankets": blankets}


def bedrock_model():
    from strands.models import BedrockModel

    return BedrockModel(model_id=os.environ.get("ATM_DEMO_MODEL", DEFAULT_MODEL_ID), temperature=0)


def build_agent(model=None, system_prompt: str = SYSTEM_PROMPT) -> Agent:
    return Agent(
        model=model if model is not None else bedrock_model(),
        tools=[get_requests, get_stock, get_dispatch_log, dispatch_blankets],
        system_prompt=system_prompt,
        tool_executor=SequentialToolExecutor(),
        callback_handler=None,
    )


def clean_answer(text: str) -> str:
    return re.sub(r"<thinking>.*?</thinking>", "", text, flags=re.DOTALL).strip()
