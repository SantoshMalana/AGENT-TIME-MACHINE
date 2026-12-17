"""Shared test setup."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_real_alerts(monkeypatch):
    """Never send real SNS messages from the test suite, even if the developer's shell has the topic set."""
    monkeypatch.delenv("ATM_ALERT_TOPIC_ARN", raising=False)
