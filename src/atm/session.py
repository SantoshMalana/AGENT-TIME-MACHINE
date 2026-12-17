"""Run an agent under the TimeMachine in-process (no subprocess, no environment variables).

Used by `atm demo`, the cloud playground runner (Lambda) and exported regression tests. The CLI
keeps using subprocesses so a developer's own script runs untouched; this module is for code
that owns the agent factory itself.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Iterable

from .store import RunStore
from .timemachine import ForkSpec, RefreshUnchanged, ReplayDivergence, TimeMachine

AgentFactory = Callable[[], Any]


class _ExpectedStops(logging.Filter):
    """Strands logs an error when the event loop ends with our deliberate early stop; hide only those."""

    def filter(self, record: logging.LogRecord) -> bool:
        text = record.getMessage()
        return not ("RefreshUnchanged" in text or "ReplayDivergence" in text)


_FILTER = _ExpectedStops()
logging.getLogger("strands.event_loop.event_loop").addFilter(_FILTER)


def run_agent(
    store: RunStore,
    agent_factory: AgentFactory,
    *,
    mode: str = "record",
    question: str | None = None,
    source: str | None = None,
    fork: ForkSpec | None = None,
    read_only: Iterable[str] = (),
    agent_name: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Run one fresh agent in record / replay / fork mode and return the finished run.

    For replay and fork the question defaults to the source run's recorded input. Early stops
    that the TimeMachine records in the run status (diverged, unchanged) are returned, not raised.
    """
    from strands.types.exceptions import EventLoopException

    agent = agent_factory()  # always a fresh agent: middleware cannot be removed once added
    machine = TimeMachine(
        store,
        mode=mode,
        source_run=source,
        fork=fork,
        read_only=read_only,
        agent_name=agent_name,
        command=None,
        run_id=run_id,
    )
    machine.install(agent, register_atexit=False)
    if question is None:
        if not machine.source:
            raise ValueError("a recording needs a question")
        question = machine.source.get("input") or ""
    try:
        agent(question)
    except (RefreshUnchanged, ReplayDivergence, EventLoopException):
        # Strands wraps exceptions raised after a tool cycle; the run status says what happened.
        if machine.run["status"] not in ("unchanged", "diverged"):
            raise
    finally:
        machine.finish()
    return machine.run
