"""Fog Mode: a winter travel agent with a planted bug, used to demo Agent Time Machine.

The agent itself lives in atm.demo.fog (so `pip install` users get it too). This script is what
a developer's own agent looks like with Agent Time Machine attached: two lines.

Run it:
    python examples/fog_mode/bot.py                      # plain run (recorded)
    atm record -- python examples/fog_mode/bot.py         # via the CLI
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running from a source checkout without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from atm import TimeMachine  # noqa: E402
from atm.demo.fog import (  # noqa: E402,F401  (re-exported for tests and users)
    DEFAULT_MODEL_ID,
    DEFAULT_QUESTION,
    READ_ONLY_TOOLS,
    REAL_STATUS_12056,
    STALE_DATA_RULE_PROMPT,
    SYSTEM_PROMPT,
    _status_feed,
    build_agent,
    clean_answer,
    find_next_train,
    get_train_status,
    get_transfer_time,
    send_alert,
)


def main() -> None:
    question = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_QUESTION
    agent = build_agent()
    TimeMachine.attach(agent, read_only=READ_ONLY_TOOLS, name="fog-mode")
    result = agent(question)
    print(clean_answer(str(result)))


if __name__ == "__main__":
    main()
