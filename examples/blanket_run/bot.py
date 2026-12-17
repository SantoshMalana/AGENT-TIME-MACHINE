"""Blanket Run: a winter-relief dispatcher with a stale-cache bug that sends a truck twice.

The agent lives in atm.demo.blanket. This script shows the two-line integration.

Run it:
    atm record -- python examples/blanket_run/bot.py     # needs Bedrock access
    atm demo --story blanket                             # the whole story offline
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from atm import TimeMachine  # noqa: E402
from atm.demo.blanket import (  # noqa: E402,F401  (re-exported for users)
    DEFAULT_QUESTION,
    DISPATCH_RULE_PROMPT,
    READ_ONLY_TOOLS,
    REAL_DISPATCH_LOG,
    SYSTEM_PROMPT,
    build_agent,
    clean_answer,
)


def main() -> None:
    question = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_QUESTION
    agent = build_agent()
    TimeMachine.attach(agent, read_only=READ_ONLY_TOOLS, name="blanket-run")
    result = agent(question)
    print(clean_answer(str(result)))


if __name__ == "__main__":
    main()
