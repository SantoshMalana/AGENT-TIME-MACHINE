import { listRuns, type RunSummary } from "../api";
import { ErrorBox, KindBadge, Loading, RunLink, VerdictBadge, useAsync } from "../components";
import { oneLine, shortId, when } from "../format";

function RunRow({ run, child }: { run: RunSummary; child?: boolean }) {
  return (
    <div className={`run-row ${child ? "child" : "root"}`}>
      <div className="run-main">
        <div className="run-meta">
          {child && <span className="branch">⑂</span>}
          <RunLink runId={run.runId}>
            <strong>{shortId(run.runId)}</strong>
          </RunLink>
          <KindBadge run={run} />
          <VerdictBadge verdict={run.verdict} />
          <span className="muted">{run.stepCount} steps · {when(run.createdAt)}</span>
        </div>
        <div className="answer">{oneLine(run.finalAnswer, 170) || <span className="muted">no answer</span>}</div>
      </div>
      <div className="run-actions">
        <a className="btn" href={`#/run/${run.runId}`}>Timeline</a>
        {run.parentRunId && (
          <a className="btn ghost" href={`#/diff/${run.parentRunId}/${run.runId}`}>
            Diff vs original
          </a>
        )}
      </div>
    </div>
  );
}

export function RunsPage() {
  const { data, error } = useAsync(() => listRuns(true), []);
  if (error) return <ErrorBox message={error} />;
  if (!data) return <Loading what="Loading runs" />;

  const ids = new Set(data.map((r) => r.runId));
  const roots = data.filter((r) => !r.parentRunId || !ids.has(r.parentRunId));
  const children = (id: string) =>
    data.filter((r) => r.parentRunId === id).sort((a, b) => a.createdAt.localeCompare(b.createdAt));

  return (
    <>
      <section className="hero">
        <h1>Rewind an AI agent. Change one thing. Prove the fix.</h1>
        <p>
          Every run below was recorded step by step. <b>Replays</b> re-run a recording exactly, with no model calls and no
          side effects. <b>Forks</b> go back to one step, change it, and run on live. Pass/fail comes from plain Python
          checks, not an AI judge.
        </p>
        <div className="legend">
          <span className="chip origin-live">live</span>
          <span className="chip origin-replayed">replayed from recording</span>
          <span className="chip origin-overridden">changed by fork</span>
          <span className="chip origin-simulated">side effect simulated</span>
        </div>
      </section>
      {roots.length === 0 && <div className="muted">No runs yet. Push some with <code>atm push --all</code>.</div>}
      {roots.map((root) => (
        <section className="tree" key={root.runId}>
          <div className="tree-q">
            <span className="muted">Question:</span> {oneLine(root.input, 220)}
          </div>
          <RunRow run={root} />
          {children(root.runId).map((c) => (
            <RunRow run={c} child key={c.runId} />
          ))}
        </section>
      ))}
    </>
  );
}
