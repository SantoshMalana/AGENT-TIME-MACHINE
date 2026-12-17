// Read-only client for the Agent Time Machine HTTP API (public demo project, no key).

export const API_URL: string =
  (import.meta.env.VITE_ATM_API as string | undefined) ?? "https://gp4jeuk1qc.execute-api.us-east-1.amazonaws.com";
export const PROJECT: string = (import.meta.env.VITE_ATM_PROJECT as string | undefined) ?? "demo";

export type Origin = "live" | "replayed" | "overridden" | "simulated" | "live-after-fork" | "refreshed";

export interface Step {
  n: number;
  type: "model" | "tool";
  origin: Origin;
  signature: string;
  name?: string;
  toolUseId?: string;
  parentStep?: number | null;
  effectClass?: "read" | "effect";
  stopReason?: string;
  status?: string;
  text?: string;
  requestBlob: string;
  responseBlob?: string;
  resultBlob?: string;
  latencyMs?: number;
}

export interface CheckResult {
  name: string;
  passed: boolean;
  message: string;
}

export interface Run {
  runId: string;
  kind: "record" | "replay" | "fork";
  parentRunId: string | null;
  forkStep: number | null;
  fork?: { at: number; toolResult?: unknown; systemPrompt?: string | null } | null;
  agentName?: string | null;
  status: string;
  createdAt: string;
  input?: string | null;
  finalAnswer?: string | null;
  steps: Step[];
  verdict?: { passed: boolean; checks: CheckResult[] } | null;
  scrubbed?: Record<string, number>;
  divergence?: { step: number; reason: string } | null;
  purpose?: string | null;
  bisect?: BisectReport | null;
}

export interface BisectCandidate {
  step: number;
  tool: string;
  trials: { runId: string; passed: boolean }[];
  flips: number;
  verdict: "confirmed" | "probable" | "no effect" | "not tested" | "data unchanged";
}

export interface BisectReport {
  createdAt: string;
  strategy?: "refresh" | "remove";
  inconclusive?: string | null;
  method: string;
  checks: string;
  repeats: number;
  candidates: BisectCandidate[];
  untested: number[];
  rootCause: { step: number; tool: string; verdict: string; flips: number; tries: number } | null;
}

export interface RunSummary {
  runId: string;
  kind: Run["kind"];
  parentRunId: string | null;
  forkStep: number | null;
  agentName?: string | null;
  status: string;
  createdAt: string;
  input?: string;
  finalAnswer?: string;
  stepCount: number;
  verdict: boolean | null;
  purpose?: string | null;
}

export interface RunDetail {
  run: Run;
  blobs: Record<string, any>;
}

export interface DiffRow {
  kind: "same" | "changed" | "replaced" | "only-in-a" | "only-in-b";
  note: string;
  a: number | null;
  b: number | null;
  first: boolean;
}

export interface DiffResult {
  a: string;
  b: string;
  rows: DiffRow[];
  summary: {
    identical: boolean;
    firstDivergence: number | null;
    sameFinalAnswer: boolean;
    sameToolOrder: boolean;
    stepsA: number;
    stepsB: number;
  };
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(`${API_URL}${path}`);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body?.error?.message ?? `HTTP ${res.status}`);
  }
  return body as T;
}

let runsCache: Promise<RunSummary[]> | null = null;
const detailCache = new Map<string, Promise<RunDetail>>();

export function listRuns(refresh = false): Promise<RunSummary[]> {
  if (!runsCache || refresh) {
    runsCache = (async () => {
      const all: RunSummary[] = [];
      let cursor: string | null = null;
      do {
        const query: string = cursor ? `?limit=100&cursor=${encodeURIComponent(cursor)}` : "?limit=100";
        const page: { items: RunSummary[]; nextCursor: string | null } = await get(`/v1/projects/${PROJECT}/runs${query}`);
        all.push(...page.items);
        cursor = page.nextCursor;
      } while (cursor && all.length < 500);
      return all;
    })();
    runsCache.catch(() => (runsCache = null));
  }
  return runsCache;
}

export function getRun(runId: string): Promise<RunDetail> {
  if (!detailCache.has(runId)) {
    const p = get<RunDetail>(`/v1/runs/${encodeURIComponent(runId)}`);
    p.catch(() => detailCache.delete(runId));
    detailCache.set(runId, p);
  }
  return detailCache.get(runId)!;
}

export function getDiff(a: string, b: string): Promise<DiffResult> {
  return get<DiffResult>(`/v1/diff?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`);
}
