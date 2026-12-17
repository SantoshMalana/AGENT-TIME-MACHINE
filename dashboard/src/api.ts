// Client for the Agent Time Machine HTTP API. Reads need no key (public projects only); the
// playground routes run the built-in Fog Mode agent on Amazon Bedrock, with server-side limits.

export const API_URL: string =
  (import.meta.env.VITE_ATM_API as string | undefined) ?? "https://gp4jeuk1qc.execute-api.us-east-1.amazonaws.com";
export const PROJECT: string = (import.meta.env.VITE_ATM_PROJECT as string | undefined) ?? "demo";
export const PLAYGROUND = "playground";
export const PLAY_ENABLED: boolean = (import.meta.env.VITE_ATM_PLAYGROUND as string | undefined) !== "0";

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
  usage?: { inputTokens?: number; outputTokens?: number; totalTokens?: number } | null;
}

export interface CheckResult {
  name: string;
  passed: boolean | null; // null: the rule does not apply to this run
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
  verdict?: { passed: boolean | null; checks: CheckResult[] } | null;
  scrubbed?: Record<string, number>;
  divergence?: { step: number; reason: string } | null;
  purpose?: string | null;
  bisect?: BisectReport | null;
}

export interface BisectTrial {
  runId: string;
  passed: boolean;
  unchanged?: boolean;
}

export interface BisectCandidate {
  step: number;
  tool: string;
  trials: BisectTrial[];
  flips: number;
  verdict: "confirmed" | "probable" | "flaky" | "no effect" | "not tested" | "data unchanged";
  placebo?: BisectTrial[]; // control group: the same fork with the step's original data
  placeboPasses?: number;
  pValue?: number | null;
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
  rootCause: {
    step: number;
    tool: string;
    verdict: string;
    flips: number;
    tries: number;
    placeboPasses?: number | null;
    placeboTries?: number | null;
    pValue?: number | null;
  } | null;
  placebo?: boolean;
  flaky?: number[];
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
  verdict: boolean | null | "n/a";
  purpose?: string | null;
  rootCauseStep?: number | null;
  modelCallsLive?: number;
  modelCallsReplayed?: number;
  tokensLive?: number;
  tokensReplayed?: number;
}

export interface RunMeta {
  projectId?: string;
  bisectStatus?: "running" | "done" | "failed" | "nothing" | null;
  bisectError?: string | null;
  bisectProgress?: string | null;
}

export interface RunDetail {
  run: Run;
  blobs: Record<string, any>;
  meta?: RunMeta;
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

const runsCache = new Map<string, Promise<RunSummary[]>>();
const detailCache = new Map<string, Promise<RunDetail>>();

export function listRuns(refresh = false, project: string = PROJECT): Promise<RunSummary[]> {
  if (!runsCache.has(project) || refresh) {
    const p = (async () => {
      const all: RunSummary[] = [];
      let cursor: string | null = null;
      do {
        const query: string = cursor ? `?limit=100&cursor=${encodeURIComponent(cursor)}` : "?limit=100";
        const page: { items: RunSummary[]; nextCursor: string | null } = await get(
          `/v1/projects/${encodeURIComponent(project)}/runs${query}`,
        );
        all.push(...page.items);
        cursor = page.nextCursor;
      } while (cursor && all.length < 500);
      return all;
    })();
    p.catch(() => runsCache.delete(project));
    runsCache.set(project, p);
  }
  return runsCache.get(project)!;
}

/** Runs of the featured project plus the playground (forks of demo runs made by visitors live there). */
export async function listAllRuns(refresh = false): Promise<RunSummary[]> {
  const [main, play] = await Promise.all([
    listRuns(refresh, PROJECT),
    PLAY_ENABLED ? listRuns(refresh, PLAYGROUND).catch(() => [] as RunSummary[]) : Promise.resolve([] as RunSummary[]),
  ]);
  const seen = new Set(main.map((r) => r.runId));
  return [...main, ...play.filter((r) => !seen.has(r.runId))];
}

export function getRun(runId: string, fresh = false): Promise<RunDetail> {
  if (!detailCache.has(runId) || fresh) {
    const p = get<RunDetail>(`/v1/runs/${encodeURIComponent(runId)}`);
    p.catch(() => detailCache.delete(runId));
    detailCache.set(runId, p);
  }
  return detailCache.get(runId)!;
}

export interface RunStatus {
  runId: string;
  meta: RunMeta;
  rootCauseStep: number | null;
}

/** Cheap status poll (DynamoDB only, no payloads). */
export function getRunStatus(runId: string): Promise<RunStatus> {
  return get<RunStatus>(`/v1/runs/${encodeURIComponent(runId)}?view=status`);
}

export function getDiff(a: string, b: string): Promise<DiffResult> {
  return get<DiffResult>(`/v1/diff?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`);
}

// ---- playground -------------------------------------------------------------------------------

export interface PlayResult {
  runId: string;
  kind: Run["kind"];
  status: string;
  passed: boolean | null;
  finalAnswer: string;
  steps: number;
  identical?: boolean;
}

export class PlayError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
  ) {
    super(message);
  }
}

async function post<T>(path: string, body: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new PlayError("Could not reach the playground. Check your connection and try again.", 0, "network");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 429 && !data?.error) {
      throw new PlayError("The playground is busy right now. Please wait a few seconds and try again.", 429, "throttled");
    }
    if ((res.status === 503 || res.status === 504) && !data?.error) {
      throw new PlayError("The agent took too long to answer. Please try again.", res.status, "timeout");
    }
    throw new PlayError(data?.error?.message ?? `Request failed (HTTP ${res.status})`, res.status, data?.error?.code ?? "error");
  }
  // New runs exist now: the next listing must not come from the cache.
  runsCache.clear();
  return data as T;
}

export interface Quota {
  visitorLeft: number;
  dailyLeft: number;
  visitorLimit: number;
  costs: Record<string, number>;
}

export async function getQuota(): Promise<Quota | null> {
  try {
    const res = await fetch(`${API_URL}/v1/play/quota`);
    return res.ok ? ((await res.json()) as Quota) : null;
  } catch {
    return null;
  }
}

export const play = {
  ask: (question: string) => post<PlayResult>("/v1/play/ask", { question }),
  replay: (runId: string) => post<PlayResult>("/v1/play/replay", { runId }),
  fork: (runId: string, at: number, change: { toolResult: unknown } | { systemPrompt: string }) =>
    post<PlayResult>("/v1/play/fork", { runId, at, ...change }),
  bisect: (runId: string) => post<{ status: string }>("/v1/play/bisect", { runId }),
};
