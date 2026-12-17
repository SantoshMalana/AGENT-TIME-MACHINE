"""Turn a recorded run into a regression test that runs in CI with no model calls and no credentials.

`atm export-test` writes a fixture (the run and its payloads) and a pytest file that calls
`replay_and_check`. The test fails in two useful ways:

* the agent's behaviour changed (prompt, tools or code): the replay diverges at a named step;
* the checks no longer give the expected verdict (for example a fixed bug came back).
"""

from __future__ import annotations

import importlib
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

AgentFactory = Callable[[], Any]


class RegressionFailure(AssertionError):
    """An exported regression test failed; the message says why and what to do."""


def load_factory(agent: str | AgentFactory) -> AgentFactory:
    """Accept a callable or a 'package.module:function' string that builds a fresh agent."""
    if callable(agent):
        return agent
    module_name, sep, attr = str(agent).partition(":")
    if not sep or not module_name or not attr:
        raise ValueError(f"agent must look like 'package.module:function', got {agent!r}")
    factory = getattr(importlib.import_module(module_name), attr)
    if not callable(factory):
        raise TypeError(f"{agent} is not callable")
    return factory


def replay_and_check(
    fixture: str | Path,
    run_id: str,
    *,
    agent: str | AgentFactory,
    checks: str | Path | list[Callable[..., Any]] | None = None,
    expect_pass: bool | None = None,
) -> dict[str, Any]:
    """Replay a recorded run against today's agent code, then re-run its checks.

    The fixture folder is copied to a temporary store first, so a test run never changes it.
    `expect_pass` defaults to the verdict stored on the recorded run.
    """
    from .checks import load_checks, overall, run_checks
    from .diff import diff_runs
    from .session import run_agent
    from .store import RunStore

    fixture = Path(fixture)
    if not (fixture / "runs" / f"{run_id}.json").is_file():
        raise FileNotFoundError(f"run {run_id} is not in fixture {fixture}")
    workdir = Path(tempfile.mkdtemp(prefix="atm-regression-"))
    try:
        shutil.copytree(fixture / "runs", workdir / "runs")
        shutil.copytree(fixture / "blobs", workdir / "blobs")
        store = RunStore(workdir)
        source = store.load_run(run_id)
        read_only = sorted({s["name"] for s in source.get("steps", []) if s["type"] == "tool" and s.get("effectClass") == "read"})
        replay = run_agent(
            store, load_factory(agent), mode="replay", source=run_id, read_only=read_only, agent_name=source.get("agentName")
        )
        if replay["status"] != "completed":
            div = replay.get("divergence") or {}
            raise RegressionFailure(
                f"the agent no longer behaves as recorded: replay diverged at step {div.get('step')} "
                f"({div.get('reason', replay['status'])}). If the change is intended, record a new run and "
                "export it again with `atm export-test`."
            )
        diff = diff_runs(source, replay)
        if not diff.identical:
            first = diff.first_divergence
            raise RegressionFailure(f"replay differs from the recording: {first.note if first else 'unknown difference'}")

        results = []
        if checks is not None:
            loaded = checks if isinstance(checks, list) else load_checks(checks)
            results = run_checks(store, replay, loaded)
            expected = expect_pass if expect_pass is not None else bool((source.get("verdict") or {}).get("passed"))
            passed = overall(results) is True
            if passed != expected:
                failing = "; ".join(f"{r.name}: {r.message}" for r in results if r.passed is False) or "all checks passed"
                raise RegressionFailure(
                    f"expected the checks to {'PASS' if expected else 'FAIL'} but they {'PASS' if passed else 'FAIL'} ({failing})"
                )
        return {"replay": replay, "checks": results, "modelCalls": 0}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def export_fixture(store_root: str | Path, run: dict[str, Any], dest: str | Path) -> int:
    """Copy one run and every payload it references into `dest` (a small, self-contained store)."""
    import json

    src, dest = Path(store_root), Path(dest)
    (dest / "runs").mkdir(parents=True, exist_ok=True)
    (dest / "blobs").mkdir(parents=True, exist_ok=True)
    digests = {s[k] for s in run.get("steps", []) for k in ("requestBlob", "responseBlob", "resultBlob") if s.get(k)}
    for digest in digests:
        shutil.copyfile(src / "blobs" / f"{digest}.json", dest / "blobs" / f"{digest}.json")
    from .cloud import shareable

    (dest / "runs" / f"{run['runId']}.json").write_text(json.dumps(shareable(run), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(digests)
