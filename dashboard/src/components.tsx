import { useEffect, useState, type ReactNode } from "react";
import Alert from "@cloudscape-design/components/alert";
import Badge, { type BadgeProps } from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import Link from "@cloudscape-design/components/link";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import type { Origin, RunDetail, RunSummary, Step } from "./api";
import { Markdown, callText, modelMessage, oneLine, readable, shortId, stepTitle, summarize, toolArgs, toolResult } from "./format";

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
  return (
    <Box textAlign="center" padding="xxl">
      <StatusIndicator type="loading">{what}</StatusIndicator>
    </Box>
  );
}

export function ErrorBox({ message }: { message: string }) {
  return (
    <Alert type="error" header="Could not load data">
      {message}
    </Alert>
  );
}

export function KindBadge({ run }: { run: Pick<RunSummary, "kind" | "forkStep" | "purpose"> }) {
  const color: BadgeProps["color"] = run.kind === "fork" ? "severity-medium" : run.kind === "replay" ? "blue" : "grey";
  const label =
    run.kind === "fork" && run.forkStep
      ? run.purpose === "bisect"
        ? `Bisect trial at step ${run.forkStep}`
        : run.purpose === "bisect-control"
          ? `Control rerun at step ${run.forkStep}`
          : `Fork at step ${run.forkStep}`
      : run.kind === "record"
        ? "Original"
        : "Replay";
  return <Badge color={color}>{label}</Badge>;
}

export type VerdictValue = boolean | null | undefined | "n/a";

/** A run's overall result: true / false, "n/a" when no rule applied, null when never checked. */
export function runVerdict(run: { verdict?: { passed: boolean | null } | null }): VerdictValue {
  if (!run.verdict) return null;
  return run.verdict.passed ?? "n/a";
}

export function Verdict({ verdict }: { verdict: VerdictValue }) {
  if (verdict === "n/a") return <StatusIndicator type="stopped">Not applicable</StatusIndicator>;
  if (verdict === null || verdict === undefined) return <StatusIndicator type="stopped">Not checked</StatusIndicator>;
  return verdict ? <StatusIndicator type="success">Passed</StatusIndicator> : <StatusIndicator type="error">Failed</StatusIndicator>;
}

const ORIGIN: Record<Origin, { label: string; color: BadgeProps["color"] }> = {
  live: { label: "Live", color: "green" },
  replayed: { label: "From recording", color: "blue" },
  overridden: { label: "Changed by fork", color: "severity-medium" },
  simulated: { label: "Simulated", color: "severity-low" },
  "live-after-fork": { label: "Live after fork", color: "green" },
  refreshed: { label: "Re-fetched live", color: "severity-medium" },
};

export function OriginBadge({ origin }: { origin: Origin }) {
  const o = ORIGIN[origin] ?? { label: origin, color: "grey" };
  return <Badge color={o.color}>{o.label}</Badge>;
}

export function StepKind({ step }: { step: Step }) {
  return <span className={`step-kind ${step.type}`}>{step.type === "model" ? "Model" : "Tool"}</span>;
}

export function Json({ value }: { value: unknown }) {
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return <pre className="json">{text}</pre>;
}

export function RunLink({ runId, children }: { runId: string; children?: ReactNode }) {
  return <Link href={`#/run/${runId}`}>{children ?? shortId(runId)}</Link>;
}

/** Compact, readable description of a step, for tables. */
export function stepLine(detail: RunDetail, step: Step): { title: string; preview: string } {
  if (step.type === "model") {
    const { text, calls } = modelMessage(detail, step);
    const preview = text ? oneLine(text, 140) : calls.map((c) => callText(c.name, c.input)).join(", ");
    return { title: stepTitle(step), preview };
  }
  return { title: stepTitle(step), preview: summarize(toolResult(detail, step), 140) };
}

function Fields({ value }: { value: unknown }) {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return <Box>{readable(value)}</Box>;
  }
  return (
    <KeyValuePairs
      columns={3}
      items={Object.entries(value as Record<string, unknown>).map(([k, v]) => ({
        label: k,
        value: v === "" || v === null ? <span className="empty-value">{readable(v)}</span> : readable(v),
      }))}
    />
  );
}

export function StepSection({
  detail,
  step,
  tone,
  note,
  actions,
}: {
  detail: RunDetail;
  step: Step;
  tone?: "root-cause" | "changed" | null;
  note?: string | null;
  actions?: ReactNode;
}) {
  const isModel = step.type === "model";
  const msg = isModel ? modelMessage(detail, step) : null;
  const result = isModel ? null : toolResult(detail, step);
  return (
    <div className={`step ${isModel ? "step-model" : "step-tool"} ${tone ? `tone-${tone}` : ""}`}>
      <ExpandableSection
        variant="container"
        defaultExpanded={!isModel || tone != null}
        headerText={`Step ${step.n} · ${stepTitle(step)}`}
        headerDescription={note ?? undefined}
        headerActions={
          <SpaceBetween direction="horizontal" size="xs" alignItems="center">
            {tone === "root-cause" && <StatusIndicator type="error">Root cause</StatusIndicator>}
            <StepKind step={step} />
            {step.effectClass === "effect" && <Badge color="severity-low">Side effect</Badge>}
            <OriginBadge origin={step.origin} />
            {actions}
          </SpaceBetween>
        }
      >
        {isModel && msg ? (
          <SpaceBetween size="s">
            {msg.text && <Markdown text={msg.text} />}
            {msg.calls.length > 0 && (
              <div>
                <Box variant="awsui-key-label">Requests</Box>
                {msg.calls.map((c, i) => (
                  <Box key={i} variant="code" display="block">
                    {callText(c.name, c.input)}
                  </Box>
                ))}
              </div>
            )}
          </SpaceBetween>
        ) : (
          <SpaceBetween size="m">
            <div>
              <Box variant="awsui-key-label">Called with</Box>
              <Box variant="code">{callText(step.name ?? "tool", toolArgs(detail, step))}</Box>
            </div>
            <div>
              <Box variant="awsui-key-label">Returned</Box>
              <Fields value={result} />
            </div>
            <ExpandableSection headerText="Raw JSON" variant="footer">
              <Json value={result} />
            </ExpandableSection>
          </SpaceBetween>
        )}
      </ExpandableSection>
    </div>
  );
}
