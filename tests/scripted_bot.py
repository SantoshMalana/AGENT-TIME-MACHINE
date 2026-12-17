"""The Fog Mode bot on a scripted offline model, so the CLI can be tested without AWS."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from atm import TimeMachine  # noqa: E402
from examples.fog_mode import bot  # noqa: E402
from tests.fake_model import ScriptedModel  # noqa: E402
from tests.test_fork_diff import AFTER_FORK_SCRIPT  # noqa: E402
from tests.test_record_replay import SCRIPT  # noqa: E402

if __name__ == "__main__":
    import os

    script = AFTER_FORK_SCRIPT if os.environ.get("ATM_MODE") == "fork" else SCRIPT
    agent = bot.build_agent(model=ScriptedModel(script))
    TimeMachine.attach(agent, read_only=bot.READ_ONLY_TOOLS, name="fog-mode")
    print(bot.clean_answer(str(agent(bot.DEFAULT_QUESTION))))
