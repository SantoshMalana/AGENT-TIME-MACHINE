# Agent Time Machine

**Monitoring tells you something went wrong. Agent Time Machine lets you go back, fix it, and prove it.**

A time-travel debugger for AI agents built with [Strands Agents](https://strandsagents.com) on Amazon Bedrock.
It records every step an agent takes, so you can:

1. **Replay** a failure exactly: no model calls, no side effects.
2. **Fork** at the broken step, change one thing, and run on from there. *(in progress)*
3. **Diff** the two runs and see where they split. *(in progress)*

Built for WeMakeDevs Winter Hacks (Dec 17-20, 2026).

## Quick start

```bash
pip install -e ".[dev]"
atm record -- python examples/fog_mode/bot.py     # record Rahul's foggy-night question
atm show last                                      # see every step
atm replay <run-id> --times 3                      # exact replay, 0 model calls
```

Two lines in your agent:

```python
from atm import TimeMachine
TimeMachine.attach(agent, read_only=["get_train_status", "get_transfer_time"])
```

Tools not listed as read-only are treated as side effects and are never re-run during replay.

## Tests

```bash
pytest
```

The tests use a scripted offline model, so they run without AWS.
