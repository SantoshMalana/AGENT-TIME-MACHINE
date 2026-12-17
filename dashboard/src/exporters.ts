// "Every fix becomes a test, and training data": the dashboard versions of
// `atm export-test` and `atm export-pairs`, computed in the browser from public runs.

import type { RunDetail, Step } from "./api";

const REPO_PIP = "git+https://github.com/SantoshMalana/AGENT-TIME-MACHINE";

const AGENTS: Record<string, { factory: string; checks: string }> = {
  "fog-mode": { factory: "atm.demo.fog:build_agent", checks: "atm.demo.fog_checks" },
  "blanket-run": { factory: "atm.demo.blanket:build_agent", checks: "atm.demo.blanket_checks" },
};

export function canExportTest(detail: RunDetail): boolean {
  return detail.run.status === "completed" && !!AGENTS[detail.run.agentName ?? ""];
}

function pyString(text: string): string {
  // A JSON string literal is also a valid Python string literal (same escapes).
  return JSON.stringify(text);
}

function slug(text: string): string {
  return text.replace(/[^0-9a-zA-Z]+/g, "_").replace(/^_+|_+$/g, "").toLowerCase();
}

/** A self-contained pytest file: the recording is embedded, so it runs anywhere atm is installed. */
export function regressionTest(detail: RunDetail): { filename: string; code: string } {
  const run = detail.run;
  const agent = AGENTS[run.agentName ?? ""];
  const passed = run.verdict?.passed;
  const expect = passed === true ? "True" : passed === false ? "False" : "None";
  const name = slug(`${run.agentName}_${run.kind}_${run.runId.slice(-6)}`);
  const what =
    run.kind === "fork"
      ? `a fork at step ${run.forkStep} of ${run.parentRunId}: the fix this test keeps fixed`
      : run.kind === "replay"
        ? `a replay of ${run.parentRunId}`
        : "an original recording";
  const bundle = { ...run } as Record<string, unknown>;
  delete bundle.projectId;
  const code = `"""Regression test exported from the Agent Time Machine dashboard.

Run ${run.runId}: ${what}.
It replays the recording against your agent code with no model calls and no credentials, then
re-runs the checks. It fails if the agent's behaviour changes (the replay diverges at a named
step) or if the checks stop giving the expected result (${passed === true ? "PASS" : passed === false ? "FAIL: the bug is reproduced" : "as recorded"}).

    pip install "${REPO_PIP}" pytest
    pytest ${`test_${name}.py`}
"""

import json

from atm.testing import replay_and_check
from ${agent.checks} import CHECKS

RUN = json.loads(${pyString(JSON.stringify(bundle))})
BLOBS = json.loads(${pyString(JSON.stringify(detail.blobs))})


def test_${name}(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "blobs").mkdir()
    (tmp_path / "runs" / (RUN["runId"] + ".json")).write_text(json.dumps(RUN), encoding="utf-8")
    for digest, blob in BLOBS.items():
        (tmp_path / "blobs" / (digest + ".json")).write_text(json.dumps(blob), encoding="utf-8")
    replay_and_check(tmp_path, RUN["runId"], agent="${agent.factory}", checks=CHECKS, expect_pass=${expect})
`;
  return { filename: `test_${name}.py`, code };
}

// ---- preference pairs (same rules as src/atm/pairs.py) ------------------------------------------

function withoutIds(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(withoutIds);
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) if (k !== "toolUseId") out[k] = withoutIds(v);
    return out;
  }
  return value;
}

/** What the model knew: every user/tool message and its own earlier tool calls (not its wording). */
function situation(messages: any[] | undefined): string {
  return JSON.stringify(
    (messages ?? []).map((m) => ({
      role: m.role,
      content: withoutIds(m.role === "assistant" ? (m.content ?? []).filter((b: any) => "toolUse" in b) : m.content ?? []),
    })),
  );
}

function systemText(system: unknown): string {
  if (typeof system === "string") return system;
  if (Array.isArray(system)) return system.map((b: any) => b?.text ?? "").join("\n");
  return "";
}

/** json.dumps(value, ensure_ascii=False): the same text the Python exporter writes. */
function pyJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(pyJson).join(", ")}]`;
  if (value && typeof value === "object") {
    return `{${Object.entries(value as Record<string, unknown>)
      .map(([k, v]) => `${JSON.stringify(k)}: ${pyJson(v)}`)
      .join(", ")}}`;
  }
  return JSON.stringify(value ?? null);
}

function blockText(block: any): string {
  if ("text" in block) return block.text;
  if ("toolUse" in block) return `[calls ${block.toolUse.name}(${pyJson(block.toolUse.input ?? {})})]`;
  if ("toolResult" in block) {
    const parts = (block.toolResult.content ?? []).map((c: any) => ("text" in c ? c.text : pyJson(c.json)));
    return `[tool result (${block.toolResult.status ?? "success"}): ${parts.join(" ")}]`;
  }
  return pyJson(block);
}

function asText(message: any): string {
  return (message?.content ?? []).map(blockText).join("\n").trim();
}

export type PairResult = { ok: true; step: number; record: unknown; rejected: string; chosen: string } | { ok: false; reason: string };

export function preferencePair(original: RunDetail, fork: RunDetail): PairResult {
  if (fork.run.verdict?.passed !== true) return { ok: false, reason: "This fork does not pass its checks, so it is not a better answer." };
  if (original.run.verdict?.passed !== false) return { ok: false, reason: "The original run does not fail its checks." };
  const at = fork.run.forkStep ?? fork.run.fork?.at ?? 1;
  const models = (d: RunDetail) => new Map(d.run.steps.filter((s) => s.type === "model").map((s) => [s.n, s] as [number, Step]));
  const a = models(original);
  const b = models(fork);
  for (const n of [...a.keys()].filter((k) => b.has(k) && k >= at).sort((x, y) => x - y)) {
    const sa = a.get(n)!;
    const sb = b.get(n)!;
    const reqA = original.blobs[sa.requestBlob];
    const reqB = fork.blobs[sb.requestBlob];
    if (situation(reqA?.messages) !== situation(reqB?.messages)) {
      return {
        ok: false,
        reason: `At step ${n} the fork's model saw different data than the original, so its better answer is a better outcome, not a better decision. Data forks prove a fix; prompt forks make training pairs.`,
      };
    }
    if (sa.signature === sb.signature) continue;
    const chosen = fork.blobs[sb.responseBlob ?? ""]?.message;
    const rejected = original.blobs[sa.responseBlob ?? ""]?.message;
    const messages = (reqA?.messages ?? []).map((m: any) => ({ role: m.role, content: [{ text: asText(m) || "(empty)" }] }));
    messages.push({
      role: "assistant",
      candidates: [
        { content: [{ text: asText(chosen) }], preferenceLabel: "preferred" },
        { content: [{ text: asText(rejected) }], preferenceLabel: "non-preferred" },
      ],
    });
    return {
      ok: true,
      step: n,
      chosen: asText(chosen),
      rejected: asText(rejected),
      record: { schemaVersion: "bedrock-conversation-2024", system: [{ text: systemText(reqA?.system_prompt) }], messages },
    };
  }
  return { ok: false, reason: "The fork made the same decisions as the original at every shared step." };
}

export function download(filename: string, text: string, type = "text/plain"): void {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
