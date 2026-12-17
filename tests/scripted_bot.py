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

    script = SCRIPT
    if os.environ.get("ATM_MODE") == "fork":
        # A control rerun (bisect's placebo) gets the ORIGINAL data back, so the scripted model
        # makes the original mistake again; any real change gets the corrected answer.
        script = SCRIPT[1:] if os.environ.get("ATM_FORK_TOOL_RESULT") else AFTER_FORK_SCRIPT
    agent = bot.build_agent(model=ScriptedModel(script))
    TimeMachine.attach(agent, read_only=bot.READ_ONLY_TOOLS, name="fog-mode")
    print(bot.clean_answer(str(agent(bot.DEFAULT_QUESTION))))
