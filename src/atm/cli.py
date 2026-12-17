"""The `atm` command line.

    atm record [--name NAME] -- python bot.py
    atm replay RUN [--times 3] [-- python bot.py]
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


def _run_agent(cmd: list[str], env_extra: dict[str, str], atm_dir: str) -> int:
    cmd = _resolve_python(cmd)
    env = {**os.environ, **env_extra, "ATM_DIR": os.path.abspath(atm_dir), "ATM_COMMAND": json.dumps(cmd)}
    return subprocess.run(cmd, env=env).returncode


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
    console.print(f"[bold]● recording[/] {run_id}")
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

    table = Table(title=f"Replaying {source['runId']} × {args.times}", show_lines=False)
    for col in ("Replay", "Steps", "Model calls to Bedrock", "Side effects re-run", "Result"):
        table.add_column(col)

    all_ok = True
    for i in range(1, args.times + 1):
        run_id = new_run_id()
        _run_agent(command, {"ATM_MODE": "replay", "ATM_SOURCE_RUN": source["runId"], "ATM_RUN_ID": run_id}, args.dir)
        try:
            replay = store.load_run(run_id)
        except RunNotFound:
            table.add_row(f"#{i}", "-", "-", "-", "[red]no run written[/]")
            all_ok = False
            continue
        live_models = sum(1 for s in replay["steps"] if s["type"] == "model" and s["origin"].startswith("live"))
        live_effects = sum(
            1 for s in replay["steps"] if s["type"] == "tool" and s["effectClass"] == "effect" and s["origin"].startswith("live")
        )
        if replay["status"] == "diverged":
            d = replay.get("divergence") or {}
            verdict = f"[red]✗ diverged at step {d.get('step')}: {escape(str(d.get('reason')))}[/]"
            all_ok = False
        elif same_behaviour(source, replay) and replay["status"] == "completed":
            verdict = "[green]✓ identical[/]"
        else:
            verdict = "[red]✗ different[/]"
            all_ok = False
        table.add_row(f"#{i}", str(len(replay["steps"])), str(live_models), str(live_effects), verdict)

    console.print(table)
    if all_ok:
        console.print("[green bold]Exact replay:[/] same steps, same answer, no model calls, no side effects.")
    return 0 if all_ok else 1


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
            decided = decided.replace("tools[", "calls ").rstrip("]") if decided.startswith("tools[") else decided
            label = "🧠 model → " + decided
        else:
            badge = " ⚡" if step.get("effectClass") == "effect" else ""
            label = f"   🔧 {step['name']}{badge}"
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
        console.print(f"[red]{err}[/]")
        return 1


if __name__ == "__main__":
    sys.exit(main())
