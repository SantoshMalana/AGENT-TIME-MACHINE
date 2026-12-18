"""The `atm` command line.

    atm record -- python bot.py
    atm replay RUN [--times 3] [-- python bot.py]
    atm fork RUN --at N (--tool-result FILE | --system-prompt FILE) [--allow-effects]
    atm diff RUN_A RUN_B
    atm check RUN [RUN ...] --checks checks.py
    atm bisect RUN --checks checks.py [--repeats 4] [--all]
    atm cloud keygen | atm cloud login --api URL --key KEY
    atm push RUN [RUN ...] | --all
    atm list
    atm show RUN

The CLI never imports the agent. It runs the developer's own command in a fresh process with
environment variables that tell TimeMachine.attach() what to do, so the same script records,
replays and forks unchanged.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .store import RunNotFound, RunStore, new_run_id

console = Console()

ORIGIN_STYLE = {
    "live": "green",
    "replayed": "cyan",
    "overridden": "bold magenta",
    "simulated": "yellow",
    "live-after-fork": "green",
}


# ---- helpers ------------------------------------------------------------------------------


def _split_command(argv: list[str]) -> tuple[list[str], list[str]]:
    """Split `atm ... -- cmd args` into (atm args, cmd)."""
    if "--" in argv:
        i = argv.index("--")
        return argv[:i], argv[i + 1 :]
    return argv, []


def _clean(text: str | None, limit: int = 160) -> str:
    text = re.sub(r"<thinking>.*?</thinking>", "", text or "", flags=re.DOTALL).strip()
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _store(args: argparse.Namespace) -> RunStore:
    return RunStore(args.dir)


def _resolve_python(cmd: list[str]) -> list[str]:
    """Run `python ...` on the same interpreter as atm itself.

    On Windows, a bare `python` in a subprocess can resolve to the global interpreter instead of
    the active virtualenv, which then cannot import strands.
    """
    if cmd and os.path.basename(cmd[0]).lower() in ("python", "python3", "python.exe", "python3.exe", "py"):
        return [sys.executable, *cmd[1:]]
    return cmd


def _run_agent(cmd: list[str], env_extra: dict[str, str], atm_dir: str, *, quiet: bool = False) -> int:
    cmd = _resolve_python(cmd)
    env = {**os.environ, **env_extra, "ATM_DIR": os.path.abspath(atm_dir), "ATM_COMMAND": json.dumps(cmd)}
    out = subprocess.DEVNULL if quiet else None
    return subprocess.run(cmd, env=env, stdout=out, stderr=out).returncode


def _preview(store: RunStore, step: dict[str, Any], limit: int = 90) -> str:
    if step["type"] == "model":
        text = _clean(step.get("text"), limit)
        if text:
            return text
        try:
            message = store.get_blob(step["responseBlob"])["message"]
            calls = [
                f"{b['toolUse']['name']}({json.dumps(b['toolUse'].get('input', {}), ensure_ascii=False)})"
                for b in message.get("content", [])
                if "toolUse" in b
            ]
            body = ", ".join(calls)
        except (OSError, KeyError, ValueError):
            body = ""
        return body if len(body) <= limit else body[: limit - 1] + "…"
    try:
        result = store.get_blob(step["resultBlob"])
        content = result.get("content") or []
        first = content[0] if content else {}
        body = first.get("text") if "text" in first else json.dumps(first.get("json", first))
    except (OSError, KeyError, ValueError):
        body = ""
    body = " ".join(str(body).split())
    return body if len(body) <= limit else body[: limit - 1] + "…"


def same_behaviour(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two runs behaved identically: same steps, same decisions, same payloads."""

    def key(step: dict[str, Any]) -> tuple:
        return (step["n"], step["type"], step["signature"], step.get("responseBlob") or step.get("resultBlob"))

    return [key(s) for s in a.get("steps", [])] == [key(s) for s in b.get("steps", [])]


# ---- commands -------------------------------------------------------------------------------


def cmd_record(args: argparse.Namespace, command: list[str]) -> int:
    if not command:
        console.print("[red]usage:[/] atm record -- python your_agent.py")
        return 2
    run_id = new_run_id()
    console.print(f"[bold]Recording[/] {run_id}")
    code = _run_agent(command, {"ATM_MODE": "record", "ATM_RUN_ID": run_id}, args.dir)
    store = _store(args)
    try:
        run = store.load_run(run_id)
    except RunNotFound:
        console.print("[red]No run was written. Did the script call TimeMachine.attach(agent)?[/]")
        return code or 1
    _print_summary(store, run)
    return code


def cmd_replay(args: argparse.Namespace, command: list[str]) -> int:
    store = _store(args)
    source = store.load_run(args.run)
    command = command or source.get("command") or []
    if not command:
        console.print("[red]This run has no stored command; pass one after --[/]")
        return 2

    replays = []
    for _ in range(args.times):
        run_id = new_run_id()
        _run_agent(command, {"ATM_MODE": "replay", "ATM_SOURCE_RUN": source["runId"], "ATM_RUN_ID": run_id}, args.dir)
        try:
            replays.append(store.load_run(run_id))
        except RunNotFound:
            replays.append(None)
    return 0 if _print_replays(source, replays) else 1


def _print_replays(source: dict[str, Any], replays: list[dict[str, Any] | None]) -> bool:
    """Replay table with what each replay avoided. Returns True when every replay was identical."""
    from .metrics import replay_savings

    table = Table(title=f"Replaying {source['runId']} × {len(replays)}", show_lines=False)
    for col in ("Replay", "Steps", "Model calls made", "Side effects re-run", "Tokens not spent", "Time", "Result"):
        table.add_column(col)
    all_ok = True
    for i, replay in enumerate(replays, start=1):
        if replay is None:
            table.add_row(f"#{i}", "-", "-", "-", "-", "-", "[red]no run written[/]")
            all_ok = False
            continue
        live_models = sum(1 for s in replay["steps"] if s["type"] == "model" and s["origin"].startswith("live"))
        live_effects = sum(
            1 for s in replay["steps"] if s["type"] == "tool" and s["effectClass"] == "effect" and s["origin"].startswith("live")
        )
        saved = replay_savings(source, replay)
        timing = "-"
        if saved["liveSeconds"] is not None and saved["replaySeconds"] is not None:
            timing = f"{saved['liveSeconds']:.1f}s live → {saved['replaySeconds']:.2f}s"
        if replay["status"] == "diverged":
            d = replay.get("divergence") or {}
            verdict = f"[red]✗ diverged at step {d.get('step')}: {escape(str(d.get('reason')))}[/]"
            all_ok = False
        elif same_behaviour(source, replay) and replay["status"] == "completed":
            verdict = "[green]✓ identical[/]"
        else:
            verdict = "[red]✗ different[/]"
            all_ok = False
        table.add_row(
            f"#{i}", str(len(replay["steps"])), str(live_models), str(live_effects), f"{saved['tokensAvoided']:,}", timing, verdict
        )
    console.print(table)
    if all_ok:
        console.print("[green bold]Exact replay:[/] same steps, same answer, no model calls, no side effects.")
    return all_ok


def cmd_fork(args: argparse.Namespace, command: list[str]) -> int:
    store = _store(args)
    source = store.load_run(args.run)
    command = command or source.get("command") or []
    if not command:
        console.print("[red]This run has no stored command; pass one after --[/]")
        return 2
    if not args.tool_result and not args.system_prompt:
        console.print("[red]A fork needs a change:[/] --tool-result FILE or --system-prompt FILE")
        return 2
    steps = {s["n"]: s for s in source.get("steps", [])}
    target = steps.get(args.at)
    if target is None:
        console.print(f"[red]Step {args.at} does not exist; this run has steps 1..{len(steps)}[/]")
        return 2
    if args.tool_result and target["type"] != "tool":
        console.print(f"[red]Step {args.at} is a model step; --tool-result needs a tool step[/]")
        return 2
    for path in (args.tool_result, args.system_prompt, args.checks):
        if path and not os.path.isfile(path):
            console.print(f"[red]File not found:[/] {escape(path)}")
            return 2

    env = {
        "ATM_MODE": "fork",
        "ATM_SOURCE_RUN": source["runId"],
        "ATM_FORK_AT": str(args.at),
        "ATM_RUN_ID": new_run_id(),
    }
    change = []
    if args.tool_result:
        env["ATM_FORK_TOOL_RESULT"] = os.path.abspath(args.tool_result)
        change.append(f"new result for {target.get('name', 'tool')} from {args.tool_result}")
    if args.system_prompt:
        env["ATM_FORK_SYSTEM_PROMPT"] = os.path.abspath(args.system_prompt)
        change.append(f"new system prompt from {args.system_prompt}")
    if args.allow_effects:
        env["ATM_ALLOW_EFFECTS"] = "1"

    console.print(
        f"[bold magenta]⑂ forking[/] {source['runId']} at step {args.at}: {escape('; '.join(change))}\n"
        f"  steps 1..{args.at - 1} replayed from the recording, step {args.at} changed, the rest runs live"
        + ("" if args.allow_effects else " (side effects simulated)")
    )
    code = _run_agent(command, env, args.dir)
    try:
        fork_run = store.load_run(env["ATM_RUN_ID"])
    except RunNotFound:
        console.print("[red]No fork run was written.[/]")
        return code or 1
    _print_summary(store, fork_run)
    console.print()
    _print_diff(store, source, fork_run)
    if args.checks:
        console.print()
        _print_checks(store, [source, fork_run], args.checks)
    return code


def _short(run: dict[str, Any]) -> str:
    label = run["kind"]
    if run.get("forkStep"):
        label += f" @{run['forkStep']}"
    return f"{run['runId'][-6:]}\n{label}"


def _print_checks(store: RunStore, runs: list[dict[str, Any]], checks_path: str) -> bool:
    from .checks import load_checks

    return _render_checks(store, runs, load_checks(checks_path), f"Checks from {checks_path}")


def _render_checks(store: RunStore, runs: list[dict[str, Any]], checks: list[Any], title: str) -> bool:
    from .checks import run_checks, verdict

    table = Table(title=title)
    table.add_column("Check")
    for run in runs:
        table.add_column(_short(run), overflow="fold")
    per_run = []
    for run in runs:
        results = run_checks(store, run, checks)
        run["verdict"] = verdict(results)
        store.save_run(run)
        per_run.append(results)
    for i, check in enumerate(per_run[0]):
        cells = []
        for results in per_run:
            r = results[i]
            mark = "[green]✓ PASS[/]" if r.passed else ("[dim]– N/A[/]" if r.passed is None else "[red bold]✗ FAIL[/]")
            cells.append(f"{mark}\n[dim]{escape(r.message)}[/]" if r.message else mark)
        table.add_row(check.name, *cells)
    from .checks import overall

    totals = []
    for results in per_run:
        ok = overall(results)
        totals.append("[green bold]PASS[/]" if ok else ("[dim]N/A[/]" if ok is None else "[red bold]FAIL[/]"))
    table.add_row("[bold]overall[/]", *totals)
    console.print(table)
    return all(overall(results) is not False for results in per_run)


def cmd_check(args: argparse.Namespace, _: list[str]) -> int:
    store = _store(args)
    if not os.path.isfile(args.checks):
        console.print(f"[red]Checks file not found:[/] {escape(args.checks)}")
        return 2
    if args.all:
        runs = [r for r in store.list_runs() if r.get("status") == "completed" and (not args.agent or r.get("agentName") == args.agent)]
    else:
        runs = [store.load_run(ref) for ref in args.runs]
    if not runs:
        console.print("[yellow]No runs to check.[/]")
        return 0
    if len(runs) > 4:  # one row per run instead of one column per run
        from .checks import load_checks, overall, run_checks, verdict

        try:
            checks = load_checks(args.checks)
        except (ImportError, SyntaxError, ValueError) as err:
            console.print(f"[red]Could not load checks from {escape(args.checks)}:[/] {escape(str(err))}")
            return 2
        table = Table(title=f"Checks from {args.checks}")
        for col in ("Run", "Kind", "Result", "Failing rules"):
            table.add_column(col, overflow="fold")
        ok = True
        for run in runs:
            results = run_checks(store, run, checks)
            run["verdict"] = verdict(results)
            store.save_run(run)
            result = overall(results)
            ok = ok and result is not False
            label = "[green]PASS[/]" if result else ("[dim]N/A[/]" if result is None else "[red]FAIL[/]")
            table.add_row(run["runId"][-6:], run["kind"], label, escape(", ".join(r.name for r in results if r.passed is False)))
        console.print(table)
        console.print("[dim]Tip: run `atm push` again to show these verdicts in the dashboard.[/]")
        return 0 if ok else 1
    try:
        ok = _print_checks(store, runs, args.checks)
    except (ImportError, SyntaxError, ValueError) as err:
        console.print(f"[red]Could not load checks from {escape(args.checks)}:[/] {escape(str(err))}")
        return 2
    console.print("[dim]Tip: run `atm push` again to show these verdicts in the dashboard.[/]")
    return 0 if ok else 1


def cmd_bisect(args: argparse.Namespace, command: list[str]) -> int:
    import tempfile

    from .bisect import NothingToBisect, bisect_run, candidate_steps
    from .checks import load_checks

    store = _store(args)
    source = store.load_run(args.run)
    command = command or source.get("command") or []
    if not command:
        console.print("[red]This run has no stored command; pass one after --[/]")
        return 2
    if not os.path.isfile(args.checks):
        console.print(f"[red]Checks file not found:[/] {escape(args.checks)}")
        return 2
    try:
        checks = load_checks(args.checks)
    except (ImportError, SyntaxError, ValueError) as err:
        console.print(f"[red]Could not load checks:[/] {escape(str(err))}")
        return 2

    suspects = candidate_steps(source)
    how = "re-fetching each one live" if args.strategy == "refresh" else "removing each one (every step is tested)"
    console.print(
        f"[bold]Bisecting[/] {source['runId']}: {len(suspects)} tool result(s), {how}, "
        f"{args.repeats} live tr{'y' if args.repeats == 1 else 'ies'} each"
        + ("" if args.no_control else " plus a control group (same data rerun)")
        + ("" if args.all or args.strategy == "remove" else ", stopping at the first step that explains the failure")
    )

    def fork_runner(step: int, change: dict[str, Any]) -> dict[str, Any]:
        run_id = new_run_id()
        env = {"ATM_MODE": "fork", "ATM_SOURCE_RUN": source["runId"], "ATM_FORK_AT": str(step), "ATM_RUN_ID": run_id}
        path = None
        if change.get("refresh"):
            env["ATM_FORK_REFRESH"] = "1"
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
                json.dump(change["toolResult"], fh)
                path = fh.name
            env["ATM_FORK_TOOL_RESULT"] = path
        try:
            _run_agent(command, env, args.dir, quiet=True)
            return store.load_run(run_id)
        finally:
            if path:
                os.remove(path)

    try:
        report = bisect_run(
            store,
            source,
            checks,
            fork_runner,
            strategy=args.strategy,
            checks_name=os.path.basename(args.checks),
            repeats=args.repeats,
            stop_at_first=not args.all,
            placebo=not args.no_control,
            on_progress=lambda msg: console.print(f"[dim]  {escape(msg)}[/]"),
        )
    except NothingToBisect as err:
        console.print(f"[green]{escape(str(err))}[/]")
        return 0
    _print_bisect(report)
    console.print("[dim]Run `atm push --all` to show this in the dashboard.[/]")
    return 0


def _print_bisect(report: dict[str, Any]) -> None:
    table = Table(title="Which step's data did the failure depend on?")
    for col in ("Step", "Tool", "Changed data: PASS", "Same data (control): PASS", "p-value", "Verdict", "Fork runs"):
        table.add_column(col, overflow="fold")
    style = {
        "confirmed": "red bold", "probable": "yellow", "flaky": "yellow", "no effect": "dim",
        "not tested": "dim", "data unchanged": "dim",
    }
    for c in report["candidates"]:
        control = c.get("placebo")
        table.add_row(
            str(c["step"]),
            c["tool"],
            "data unchanged" if c["verdict"] == "data unchanged" else f"{c['flips']}/{len(c['trials'])}",
            f"{c['placeboPasses']}/{len(control)}" if control else "-",
            f"{c['pValue']:.3f}" if c.get("pValue") is not None else "-",
            f"[{style.get(c['verdict'], 'dim')}]{c['verdict']}[/]",
            ", ".join(t["runId"][-6:] for t in c["trials"] + (control or [])),
        )
    console.print(table)
    root = report["rootCause"]
    if report.get("inconclusive"):
        console.print(f"[yellow bold]Inconclusive:[/] {escape(report['inconclusive'])}")
    elif root:
        change = "fresh data for that step" if report["strategy"] == "refresh" else "that step's result removed"
        evidence = f"{root['flips']}/{root['tries']} tries pass"
        if root.get("placeboTries"):
            evidence += f" vs {root['placeboPasses']}/{root['placeboTries']} with the same data, p = {root['pValue']:.3f}"
        console.print(
            f"[red bold]Root cause: step {root['step']} ({root['tool']})[/], {root['verdict']} ({evidence}). "
            f"With {change}, the agent stops making the mistake."
        )
    elif report.get("flaky"):
        console.print(
            "[yellow]Flaky: rerunning with the SAME data passes about as often as with changed data, so this failure "
            "comes from model randomness, not from one step's data.[/]"
        )
    else:
        console.print("[yellow]No single tool result explains the failure; the cause is likely in the prompt or the model's reasoning.[/]")
    if report["untested"]:
        console.print(f"[dim]Not tested (stopped early): steps {', '.join(map(str, report['untested']))}. Use --all to test them.[/]")


def _demo_story(name: str) -> dict[str, Any]:
    from .demo import blanket, fog
    from .demo.blanket_checks import CHECKS as BLANKET_CHECKS
    from .demo.fog_checks import CHECKS as FOG_CHECKS
    from .demo.policy_model import BlanketPolicyModel, FogPolicyModel

    if name == "blanket":
        return {
            "module": blanket, "checks": BLANKET_CHECKS, "offline_model": BlanketPolicyModel, "agent_name": "blanket-run",
            "title": "the Blanket Run story", "feed": "BLANKET_FEED",
            "record": "Record: the coordinator starts the evening run while the dispatch log serves a stale cache",
            "fork_tool": "get_dispatch_log", "fix": blanket.REAL_DISPATCH_LOG,
            "fork": "Fork: rewind to the dispatch log, give it the real log, run on live (trucks are simulated)",
            "bisect": "Bisect: find the root cause automatically (the log service is back)",
        }
    return {
        "module": fog, "checks": FOG_CHECKS, "offline_model": FogPolicyModel, "agent_name": "fog-mode",
        "title": "the Fog Mode story", "feed": "FOG_FEED",
        "record": "Record: Rahul asks Fog Mode during the fog outage",
        "fork_tool": "get_train_status", "fix": fog.REAL_STATUS_12056,
        "fork": "Fork: rewind to the train status, give it the real data, run on live",
        "bisect": "Bisect: find the root cause automatically (the feed has recovered)",
    }


def cmd_demo(args: argparse.Namespace, _: list[str]) -> int:
    """The whole story in one command. Offline by default: no AWS account, no API key."""
    from .bisect import bisect_run
    from .checks import run_checks, verdict
    from .session import run_agent
    from .timemachine import ForkSpec

    story = _demo_story(args.story)
    agent_module = story["module"]
    checks = story["checks"]
    store = RunStore(args.store)

    def factory() -> Any:
        return agent_module.build_agent(model=None if args.live else story["offline_model"]())

    def go(**kw: Any) -> dict[str, Any]:
        return run_agent(store, factory, read_only=agent_module.READ_ONLY_TOOLS, agent_name=story["agent_name"], **kw)

    from .demo import notify

    def sent() -> int:
        return len(notify.SENT)

    channel = "via Amazon SNS" if os.environ.get("ATM_ALERT_TOPIC_ARN") else "printed; set ATM_ALERT_TOPIC_ARN to send them through Amazon SNS"
    feed = story["feed"]
    previous_feed = os.environ.get(feed)
    os.environ[feed] = "outage"
    try:
        console.rule(f"[bold]Agent Time Machine: {story['title']}[/]")
        console.print(
            f"Model: {'Amazon Bedrock (live)' if args.live else 'built-in offline model (no AWS needed)'}   "
            f"Runs saved to: {os.path.abspath(args.store)}\n"
        )

        console.rule(f"1  {story['record']}")
        before = sent()
        source = go(question=agent_module.DEFAULT_QUESTION)
        _print_summary(store, source)
        console.print(f"Real side effects sent by the recording: [bold]{sent() - before}[/] ({channel})")

        console.rule("2  Check: plain Python rules, no AI judge")
        _render_checks(store, [source], checks, "Checks on the original run")

        console.rule("3  Replay the failure exactly, three times")
        before = sent()
        replays = [go(mode="replay", source=source["runId"]) for _ in range(3)]
        for replay in replays:  # checks cost nothing, so replays carry a verdict too
            replay["verdict"] = verdict(run_checks(store, replay, checks))
            store.save_run(replay)
        _print_replays(source, replays)
        console.print(f"Real side effects sent by the 3 replays: [bold green]{sent() - before}[/]")

        console.rule(f"4  {story['fork']}")
        fix_step = next(s["n"] for s in source["steps"] if s["type"] == "tool" and s["name"] == story["fork_tool"])
        before = sent()
        fork = go(mode="fork", source=source["runId"], fork=ForkSpec(at=fix_step, tool_result=story["fix"]))
        _print_diff(store, source, fork)
        console.print(f"Real side effects sent by the fork: [bold green]{sent() - before}[/] (simulated after the fork point)")
        _render_checks(store, [source, fork], checks, "Original vs fork")

        console.rule(f"5  {story['bisect']}")
        os.environ[feed] = "recovered"

        def runner(step: int, change: dict[str, Any]) -> dict[str, Any]:
            spec = ForkSpec(at=step, refresh=bool(change.get("refresh")), tool_result=change.get("toolResult"))
            return go(mode="fork", source=source["runId"], fork=spec)

        report = bisect_run(
            store, source, checks, runner, repeats=args.repeats, stop_at_first=False,
            on_progress=lambda msg: console.print(f"[dim]  {escape(msg)}[/]"),
        )
        _print_bisect(report)

        console.rule("Done")
        short = source["runId"][-6:]
        console.print(
            "Explore what just happened:\n"
            f"  atm --dir {args.store} list\n"
            f"  atm --dir {args.store} show {short}\n"
            f"  atm --dir {args.store} diff {short} {fork['runId'][-6:]}\n"
            f"  atm --dir {args.store} stats\n"
            + ("  atm demo --story blanket      (a second story: a side-effect bug)\n" if args.story == "fog" else "")
            + "Live dashboard: https://main.d2oumwbp2wd58q.amplifyapp.com"
        )
        return 0
    finally:
        if previous_feed is None:
            os.environ.pop(feed, None)
        else:
            os.environ[feed] = previous_feed


TEST_TEMPLATE = '''"""Regression test exported by `atm export-test` from run {run_id}.

{description}
It replays the recording against today's agent code with no model calls and no credentials,
then re-runs the checks. It fails if the agent's behaviour changes (the replay diverges at a
named step) or if the checks stop giving the expected result ({expected}).
"""

from pathlib import Path

from atm.testing import replay_and_check

FIXTURE = Path(__file__).parent / "fixtures" / "{name}"


def test_{name}():
    replay_and_check(
        FIXTURE,
        "{run_id}",
        agent="{agent}",
        checks=FIXTURE / "checks.py",
        expect_pass={expect},
    )
'''


def cmd_export_test(args: argparse.Namespace, _: list[str]) -> int:
    import shutil

    from .checks import load_checks, run_checks
    from .testing import export_fixture, load_factory

    store = _store(args)
    run = store.load_run(args.run)
    if run.get("status") != "completed":
        console.print(f"[red]Run {run['runId']} did not complete ({run.get('status')}); export a completed run.[/]")
        return 2
    if not os.path.isfile(args.checks):
        console.print(f"[red]Checks file not found:[/] {escape(args.checks)}")
        return 2
    try:
        load_factory(args.agent)
    except (ImportError, AttributeError, ValueError, TypeError) as err:
        console.print(f"[red]Cannot load the agent factory {escape(args.agent)}:[/] {escape(str(err))}")
        console.print("[dim]Pass --agent package.module:function, a function that returns a fresh agent.[/]")
        return 2
    try:
        results = run_checks(store, run, load_checks(args.checks))
    except (ImportError, SyntaxError, ValueError) as err:
        console.print(f"[red]Could not load checks from {escape(args.checks)}:[/] {escape(str(err))}")
        return 2
    from .checks import overall

    passed = overall(results) is True
    expect = passed if args.expect == "auto" else args.expect == "pass"

    default_name = f"{run.get('agentName') or 'agent'}_{run['kind']}_{run['runId'][-6:]}"
    name = re.sub(r"[^0-9a-zA-Z_]", "_", args.name or default_name).strip("_").lower() or "run"
    if name[0].isdigit():
        name = f"run_{name}"
    out = Path(args.out)
    fixture = out / "fixtures" / name
    test_file = out / f"test_{name}.py"
    if (fixture.exists() or test_file.exists()) and not args.force:
        console.print(f"[red]{escape(str(test_file))} already exists; pass --force to overwrite.[/]")
        return 2
    payloads = export_fixture(store.root, run, fixture)
    shutil.copyfile(args.checks, fixture / "checks.py")

    if run["kind"] == "fork":
        description = f"A fork at step {run.get('forkStep')} of {run.get('parentRunId')}: the fix this test keeps fixed."
    elif run["kind"] == "replay":
        description = f"A replay of {run.get('parentRunId')}."
    else:
        description = "An original recording."
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text(
        TEST_TEMPLATE.format(
            run_id=run["runId"],
            name=name,
            agent=args.agent,
            expect=expect,
            expected="checks PASS" if expect else "checks FAIL, the bug is reproduced",
            description=description,
        ),
        encoding="utf-8",
    )
    console.print(f"[green]Exported[/] run {run['runId']} ({len(run['steps'])} steps, {payloads} payloads)")
    console.print(f"  fixture: {escape(str(fixture))}")
    console.print(f"  test:    {escape(str(test_file))}  (expects checks to {'PASS' if expect else 'FAIL'})")
    console.print(f"[dim]Run it: python -m pytest {escape(str(test_file))}  (no model calls, no credentials)[/]")
    return 0


def cmd_export_pairs(args: argparse.Namespace, _: list[str]) -> int:
    from .pairs import FORMATS, collect_pairs

    store = _store(args)
    pairs, skipped = collect_pairs(store, args.runs or None)
    table = Table(title="Preference pairs from forks that fixed a failure")
    for col in ("Original", "Fixed by", "Step", "Rejected (original)", "Chosen (fork)"):
        table.add_column(col, overflow="fold")
    for p in pairs:
        table.add_row(
            p["meta"]["originalRun"][-6:], p["meta"]["fixedRun"][-6:], str(p["step"]),
            escape(p["meta"]["rejectedDecision"]), escape(p["meta"]["chosenDecision"]),
        )
    if pairs:
        console.print(table)
    for s in skipped:
        console.print(f"[dim]skipped fork {s['fork'][-6:]}: {escape(s['reason'])}[/]")
    if not pairs:
        console.print("[yellow]No preference pairs yet.[/] Pairs come from prompt forks that turn a failing run into a passing one.")
        return 1
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    convert = FORMATS[args.format]
    with open(out, "w", encoding="utf-8") as fh:
        for p in pairs:
            fh.write(json.dumps(convert(p), ensure_ascii=False) + "\n")
    console.print(f"[green]Wrote {len(pairs)} pair(s)[/] to {escape(str(out))} ({args.format} format)")
    if args.format == "nova":
        console.print("[dim]Nova DPO on SageMaker AI expects this preference format; AWS recommends on the order of 1,000 pairs.[/]")
    return 0


def cmd_stats(args: argparse.Namespace, _: list[str]) -> int:
    from .metrics import store_stats

    s = store_stats(_store(args))
    if not s["runs"]:
        console.print("No runs yet.")
        return 0
    table = Table(title=f"Run store: {os.path.abspath(args.dir)}", show_header=False)
    table.add_column("What")
    table.add_column("Value", justify="right")
    kinds = ", ".join(f"{v} {k}" for k, v in sorted(s["byKind"].items()))
    table.add_row("Runs", f"{s['runs']} ({kinds})")
    table.add_row("Payload references", f"{s['payloadReferences']:,}")
    table.add_row("Unique payloads stored", f"{s['uniquePayloads']:,}")
    saved = 1 - (s["bytesOnDisk"] / s["bytesWithoutDedup"]) if s["bytesWithoutDedup"] else 0
    table.add_row("Storage", f"{s['bytesOnDisk'] / 1024:,.0f} KB (vs {s['bytesWithoutDedup'] / 1024:,.0f} KB without de-duplication, {saved:.0%} saved)")
    table.add_row("Tokens spent on live model calls", f"{s['tokensSpentLive']:,}")
    table.add_row("Tokens served from recordings instead", f"{s['tokensServedFromRecordings']:,}")
    console.print(table)
    if s.get("offlineModelRuns"):
        console.print(
            f"[dim]{s['offlineModelRuns']} run(s) used the offline stand-in model from atm demo, not Bedrock: "
            "their token counts are fixed placeholders, and no tokens were billed.[/]"
        )
    return 0


def cmd_diff(args: argparse.Namespace, _: list[str]) -> int:
    store = _store(args)
    a = store.load_run(args.a)
    b = store.load_run(args.b)
    _print_diff(store, a, b)
    return 0


def _diff_label(store: RunStore, step: dict[str, Any] | None) -> str:
    if step is None:
        return ""
    if step["type"] == "model":
        decided = step["signature"].replace("model→", "")
        decided = "calls " + decided[6:-1] if decided.startswith("tools[") else "final answer"
        return f"{step['n']}. model: {decided}"
    return f"{step['n']}. tool {step['name']}: {_preview(store, step, 60)}"


def _print_diff(store: RunStore, a: dict[str, Any], b: dict[str, Any]) -> None:
    from .diff import CHANGED, ONLY_A, ONLY_B, REPLACED, SAME, diff_runs

    result = diff_runs(a, b)
    first = result.first_divergence
    table = Table(title=f"Diff  A = {a['runId']}   B = {b['runId']}", show_lines=False)
    table.add_column("A", overflow="fold", ratio=1)
    table.add_column("B", overflow="fold", ratio=1)
    table.add_column("", overflow="fold")
    style = {SAME: "dim", CHANGED: "yellow", REPLACED: "red", ONLY_A: "red", ONLY_B: "green"}
    for row in result.rows:
        s = style[row.kind]
        marker = row.note
        if row is first:
            marker = f"FIRST DIVERGENCE: {row.note}"
            s = "bold " + s
        table.add_row(
            f"[{s}]{escape(_diff_label(store, row.a))}[/]",
            f"[{s}]{escape(_diff_label(store, row.b))}[/]",
            f"[{s}]{escape(marker)}[/]",
        )
    console.print(table)
    summary = result.summary()
    if summary["identical"]:
        console.print("[green bold]Identical runs.[/]")
        return
    console.print(
        f"[bold]First divergence:[/] step {summary['firstDivergence']}   "
        f"[bold]Same tool order:[/] {'yes' if summary['sameToolOrder'] else 'no'}   "
        f"[bold]Same final answer:[/] {'yes' if summary['sameFinalAnswer'] else 'no'}"
    )
    if not summary["sameFinalAnswer"]:
        console.print(f"[red]A:[/] {escape(_clean(a.get('finalAnswer'), 300))}")
        console.print(f"[green]B:[/] {escape(_clean(b.get('finalAnswer'), 300))}")


def cmd_cloud(args: argparse.Namespace, _: list[str]) -> int:
    from .cloud import generate_key, save_config

    if args.action == "keygen":
        key, digest = generate_key()
        console.print("[bold]API key[/] (keep it secret, it is shown once):")
        console.print(f"  {key}")
        console.print("[bold]Key hash[/] (give this to the SAM stack as ApiKeyHash):")
        console.print(f"  {digest}")
        return 0
    if not args.api or not args.key:
        console.print("[red]usage:[/] atm cloud login --api https://... --key atm_... [--project demo]")
        return 2
    path = save_config(args.api, args.key, args.project)
    console.print(f"[green]Saved[/] cloud config to {path} (project '{args.project}')")
    return 0


def cmd_push(args: argparse.Namespace, _: list[str]) -> int:
    from .cloud import CloudError, load_config, push_run

    store = _store(args)
    try:
        config = load_config()
    except CloudError as err:
        console.print(f"[red]{err}[/]")
        return 1
    if args.project:
        config = {**config, "project": args.project}
    runs = store.list_runs() if args.all else [store.load_run(ref) for ref in args.runs]
    runs = [r for r in runs if r.get("status") != "running"]
    if not runs:
        console.print("Nothing to push.")
        return 0
    failed = 0
    for run in sorted(runs, key=lambda r: r.get("createdAt", "")):
        try:
            result = push_run(store, run, config)
            console.print(
                f"[green]pushed[/] {run['runId']}  {run['kind']:<6} "
                f"{result['uploaded']} new payloads, {result['alreadyStored']} already in S3"
            )
        except CloudError as err:
            failed += 1
            console.print(f"[red]✗ {run['runId']}: {escape(str(err))}[/]")
        except OSError as err:
            failed += 1
            console.print(f"[red]✗ {run['runId']}: a stored payload is missing locally ({escape(str(err))})[/]")
    console.print(f"Pushed {len(runs) - failed} run(s) to project '{config['project']}' at {config['api']}")
    return 1 if failed else 0


def cmd_pull(args: argparse.Namespace, _: list[str]) -> int:
    from .cloud import CloudError, list_project_runs, pull_run

    store = _store(args)
    try:
        ids = list(args.runs)
        if args.project:
            ids += [r["runId"] for r in list_project_runs(args.project, args.api)]
        if not ids:
            console.print("[red]Give run ids, or --project NAME to pull a whole project.[/]")
            return 2
        for run_id in dict.fromkeys(ids):
            run = pull_run(store, run_id, args.api)
            console.print(f"[green]pulled[/] {run['runId']}  {run['kind']:<6} {len(run.get('steps', []))} steps")
    except CloudError as err:
        console.print(f"[red]{escape(str(err))}[/]")
        return 1
    console.print(f"[dim]Saved to {escape(str(store.root))}. Replay one offline: atm --dir {escape(str(store.root))} replay <run> -- python <your agent>[/]")
    return 0


def cmd_list(args: argparse.Namespace, _: list[str]) -> int:
    store = _store(args)
    runs = store.list_runs()
    if not runs:
        console.print("No runs yet. Try: atm record -- python examples/fog_mode/bot.py")
        return 0
    table = Table(title="Runs (newest first)")
    for col in ("Run", "Kind", "Agent", "Status", "Steps", "Parent", "Answer"):
        table.add_column(col, overflow="fold")
    for run in runs[: args.limit]:
        parent = run.get("parentRunId") or ""
        if run.get("forkStep"):
            parent = f"{parent} @ step {run['forkStep']}"
        table.add_row(
            run["runId"],
            run["kind"],
            escape(run.get("agentName") or ""),
            run["status"],
            str(len(run.get("steps", []))),
            parent,
            escape(_clean(run.get("finalAnswer"), 60)),
        )
    console.print(table)
    return 0


def cmd_show(args: argparse.Namespace, _: list[str]) -> int:
    store = _store(args)
    run = store.load_run(args.run)
    _print_summary(store, run)
    return 0


def _print_summary(store: RunStore, run: dict[str, Any]) -> None:
    title = f"{run['runId']}  ·  {run['kind']}  ·  {run['status']}"
    if run.get("parentRunId"):
        title += f"  ·  from {run['parentRunId']}"
        if run.get("forkStep"):
            title += f" @ step {run['forkStep']}"
    table = Table(title=title, show_lines=False)
    table.add_column("#", justify="right")
    table.add_column("Step")
    table.add_column("Origin")
    table.add_column("What happened", overflow="fold")
    for step in run.get("steps", []):
        style = ORIGIN_STYLE.get(step["origin"], "white")
        if step["type"] == "model":
            decided = step["signature"].replace("model→", "")
            decided = decided.replace("tools[", "calls ").rstrip("]") if decided.startswith("tools[") else "final answer"
            label = "model  " + decided
        else:
            badge = "  [side effect]" if step.get("effectClass") == "effect" else ""
            label = f"  tool   {step['name']}{badge}"
        table.add_row(str(step["n"]), escape(label), f"[{style}]{step['origin']}[/]", escape(_preview(store, step)))
    if run.get("input"):
        console.print(f"[bold]User:[/] {escape(_clean(run['input'], 400))}")
    console.print(table)
    if run.get("divergence"):
        d = run["divergence"]
        console.print(f"[red bold]Diverged at step {d.get('step')}:[/] {escape(str(d.get('reason')))}")
    if run.get("finalAnswer"):
        console.print(f"[bold]Answer:[/] {escape(_clean(run['finalAnswer'], 600))}")


# ---- entry point ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="atm", description="Agent Time Machine: record, replay, fork and diff agent runs.")
    parser.add_argument("--dir", default=os.environ.get("ATM_DIR", ".atm"), help="run store directory (default .atm)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("record", help="run an agent and record every step").set_defaults(func=cmd_record)

    p = sub.add_parser("replay", help="replay a recorded run exactly, with no model calls")
    p.add_argument("run", help="run id, unique prefix/suffix, or 'last'")
    p.add_argument("--times", type=int, default=1, help="replay N times to prove it is identical")
    p.set_defaults(func=cmd_replay)

    p = sub.add_parser("fork", help="rewind to a step, change one thing, and run on from there")
    p.add_argument("run", help="run id, unique prefix/suffix, or 'last'")
    p.add_argument("--at", type=int, required=True, help="step number to change")
    p.add_argument("--tool-result", help="JSON file with the new result for the tool at --at")
    p.add_argument("--system-prompt", help="text file with the new system prompt, used from --at onwards")
    p.add_argument("--allow-effects", action="store_true", help="really run side-effect tools after the fork")
    p.add_argument("--checks", help="checks file: show pass/fail for the original and the fork")
    p.set_defaults(func=cmd_fork)

    p = sub.add_parser("check", help="run pass/fail checks (plain Python rules) on one or more runs")
    p.add_argument("runs", nargs="*", help="run ids, prefixes/suffixes, or 'last'")
    p.add_argument("--checks", required=True, help="Python file with check_* functions")
    p.add_argument("--all", action="store_true", help="check every completed run in the store")
    p.add_argument("--agent", help="with --all: only runs of this agent (e.g. fog-mode)")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("bisect", help="find the step whose data caused a failure, by experiment")
    p.add_argument("run", help="a run that fails its checks")
    p.add_argument("--checks", required=True, help="Python file with check_* functions")
    p.add_argument("--repeats", type=int, default=4, help="live tries per step, and as many control reruns (default 4: p = 0.014 at best)")
    p.add_argument("--no-control", action="store_true", help="skip the control group (same data rerun); cheaper, weaker evidence")
    p.add_argument(
        "--strategy",
        choices=["refresh", "remove"],
        default="refresh",
        help="refresh: re-fetch one tool result live (default); remove: replace it with 'unavailable'",
    )
    p.add_argument("--all", action="store_true", help="test every step instead of stopping at the first cause")
    p.set_defaults(func=cmd_bisect)

    p = sub.add_parser("diff", help="compare two runs and show where they split")
    p.add_argument("a")
    p.add_argument("b")
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("demo", help="run the whole Fog Mode story in one command (offline, no AWS needed)")
    p.add_argument("--live", action="store_true", help="use Amazon Bedrock instead of the built-in offline model")
    p.add_argument("--store", default=".atm-demo", help="where the demo's runs go (default .atm-demo)")
    p.add_argument("--repeats", type=int, default=4, help="bisect tries per step, plus as many control reruns (default 4)")
    p.add_argument("--story", choices=["fog", "blanket"], default="fog", help="fog (default): stale train data; blanket: a stale cache that sends a truck twice")
    p.set_defaults(func=cmd_demo)

    sub.add_parser("stats", help="storage and token numbers for this run store").set_defaults(func=cmd_stats)

    p = sub.add_parser("export-pairs", help="turn forks that fixed a failure into preference pairs (DPO training data)")
    p.add_argument("runs", nargs="*", help="fork runs to export (default: every fork in the store)")
    p.add_argument("--out", default="pairs.jsonl", help="output JSONL file (default pairs.jsonl)")
    p.add_argument("--format", choices=["generic", "nova"], default="generic", help="generic prompt/chosen/rejected, or Amazon Nova's DPO format")
    p.set_defaults(func=cmd_export_pairs)

    p = sub.add_parser("export-test", help="turn a run into a pytest regression test (replays offline in CI)")
    p.add_argument("run", help="run id, prefix/suffix, or 'last' (usually the fork that fixed the bug)")
    p.add_argument("--checks", required=True, help="checks file (copied next to the fixture)")
    p.add_argument("--agent", required=True, help="package.module:function that returns a fresh agent")
    p.add_argument("--out", default="tests/regression", help="folder for the test and its fixture")
    p.add_argument("--name", help="test name (default: agent, kind and run id)")
    p.add_argument("--expect", choices=["auto", "pass", "fail"], default="auto", help="expected verdict (default: as recorded)")
    p.add_argument("--force", action="store_true", help="overwrite an existing export")
    p.set_defaults(func=cmd_export_test)

    p = sub.add_parser("cloud", help="set up the AWS backend: keygen, login")
    p.add_argument("action", choices=["keygen", "login"])
    p.add_argument("--api", help="API URL from the SAM stack output")
    p.add_argument("--key", help="API key from `atm cloud keygen`")
    p.add_argument("--project", default="demo", help="project id (default: demo, the public one)")
    p.set_defaults(func=cmd_cloud)

    p = sub.add_parser("push", help="upload runs to AWS (S3 + DynamoDB) for the dashboard")
    p.add_argument("runs", nargs="*", help="run ids, prefixes/suffixes, or 'last'")
    p.add_argument("--all", action="store_true", help="push every local run")
    p.add_argument("--project", help="push to this project instead of the one from `atm cloud login`")
    p.set_defaults(func=cmd_push)

    p = sub.add_parser("pull", help="download public runs (or your project's) into the local store")
    p.add_argument("runs", nargs="*", help="run ids to download")
    p.add_argument("--project", help="download every run of this project (e.g. demo or playground)")
    p.add_argument("--api", help="API URL (default: your `atm cloud login`, else the public demo API)")
    p.set_defaults(func=cmd_pull)

    p = sub.add_parser("list", help="list recorded runs")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", help="show a run's timeline")
    p.add_argument("run")
    p.set_defaults(func=cmd_show)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    atm_args, command = _split_command(argv)
    args = build_parser().parse_args(atm_args)
    try:
        return args.func(args, command)
    except RunNotFound as err:
        console.print(f"[red]{escape(str(err))}[/]")
        return 1
    except KeyboardInterrupt:
        console.print("[yellow]Interrupted.[/]")
        return 130


if __name__ == "__main__":
    sys.exit(main())
