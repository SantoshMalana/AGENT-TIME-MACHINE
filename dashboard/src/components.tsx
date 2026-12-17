import { useEffect, useState, type ReactNode } from "react";
import type { Origin, RunDetail, RunSummary, Step } from "./api";
import { Markdown, decision, modelMessage, oneLine, shortId, toolArgs, toolResult } from "./format";

export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]): { data?: T; error?: string } {
  const [state, setState] = useState<{ data?: T; error?: string }>({});
  useEffect(() => {
    let alive = true;
    setState({});
    fn().then(
      (data) => alive && setState({ data }),
      (err: Error) => alive && setState({ error: err.message }),
    );
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return state;
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <div className="loading">{what}…</div>;
}

export function ErrorBox({ message }: { message: string }) {
  return <div className="error">Could not load: {message}</div>;
}

export function KindBadge({ run }: { run: Pick<RunSummary, "kind" | "forkStep"> }) {
  const label = run.kind === "fork" && run.forkStep ? `fork @ step ${run.forkStep}` : run.kind;
  return <span className={`badge kind-${run.kind}`}>{label}</span>;
}

export function VerdictBadge({ verdict }: { verdict: boolean | null | undefined }) {
  if (verdict === null || verdict === undefined) return <span className="badge verdict-none">not checked</span>;
  return verdict ? <span className="badge verdict-pass">✓ PASS</span> : <span className="badge verdict-fail">✗ FAIL</span>;
}

const ORIGIN_LABEL: Record<Origin, string> = {
  live: "live",
  replayed: "replayed from recording",
  overridden: "changed by fork",
  simulated: "side effect simulated",
  "live-after-fork": "live after fork",
};

export function OriginChip({ origin }: { origin: Origin }) {
  return <span className={`chip origin-${origin}`}>{ORIGIN_LABEL[origin] ?? origin}</span>;
}

export function Json({ value }: { value: unknown }) {
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return <pre className="json">{text}</pre>;
}

export function RunLink({ runId, children }: { runId: string; children?: ReactNode }) {
  return <a href={`#/run/${runId}`}>{children ?? shortId(runId)}</a>;
}

/** One line per step, for diff rows. */
export function stepLine(detail: RunDetail, step: Step): { title: string; preview: string } {
  if (step.type === "model") {
    const { text, calls } = modelMessage(detail, step);
    const preview = text ? oneLine(text, 120) : calls.map((c) => `${c.name}(${JSON.stringify(c.input)})`).join(", ");
    return { title: `🧠 model ${decision(step)}`, preview };
  }
  const result = toolResult(detail, step);
  return { title: `🔧 ${step.name}${step.effectClass === "effect" ? " ⚡" : ""}`, preview: oneLine(JSON.stringify(result), 120) };
}

export function StepCard({
  detail,
  step,
  tone,
  note,
}: {
  detail: RunDetail;
  step: Step;
  tone?: "root-cause" | "changed" | null;
  note?: ReactNode;
}) {
  const [open, setOpen] = useState(step.type === "tool" || tone != null);
  const isModel = step.type === "model";
  const msg = isModel ? modelMessage(detail, step) : null;
  return (
    <div className={`step step-${step.type} ${tone ? `tone-${tone}` : ""}`}>
      <div className="step-rail">
        <div className="step-dot">{isModel ? "🧠" : "🔧"}</div>
      </div>
      <div className="step-body">
        <button className="step-head" onClick={() => setOpen(!open)} aria-expanded={open}>
          <span className="step-n">{step.n}</span>
          <span className="step-title">
            {isModel ? (
              <>Model {decision(step)}</>
            ) : (
              <>
                {step.name}
                {step.effectClass === "effect" && <span className="effect" title="Side effect: never repeated on replay">⚡ side effect</span>}
              </>
            )}
          </span>
          <OriginChip origin={step.origin} />
          <span className="caret">{open ? "▾" : "▸"}</span>
        </button>
        {note && <div className="step-note">{note}</div>}
        {open && (
          <div className="step-detail">
            {isModel && msg && (
              <>
                {msg.text && <Markdown text={msg.text} />}
                {msg.calls.map((c, i) => (
                  <div className="call" key={i}>
                    → asks for <code>{c.name}</code> <code className="args">{JSON.stringify(c.input)}</code>
                  </div>
                ))}
              </>
            )}
            {!isModel && (
              <>
                <div className="kv">
                  <span>arguments</span>
                  <code className="args">{JSON.stringify(toolArgs(detail, step))}</code>
                </div>
                <div className="kv">
                  <span>result</span>
                </div>
                <Json value={toolResult(detail, step)} />
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
