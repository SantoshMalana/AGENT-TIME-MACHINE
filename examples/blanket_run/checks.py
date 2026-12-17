"""Pass/fail rules for Blanket Run (the implementation lives in atm.demo.blanket_checks).

    atm check <run> [<run> ...] --checks examples/blanket_run/checks.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from atm.demo.blanket_checks import check_no_double_dispatch, check_within_stock_and_requests  # noqa: E402,F401
