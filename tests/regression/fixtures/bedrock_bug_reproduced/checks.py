"""Pass/fail rules for Fog Mode (the implementation lives in atm.demo.fog_checks).

    atm check <run> [<run> ...] --checks examples/fog_mode/checks.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from atm.demo.fog_checks import check_no_false_confidence, check_no_invented_trains  # noqa: E402,F401
