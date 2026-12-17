import { getRun, listRuns, type RunSummary } from "../api";
import { ErrorBox, KindBadge, Loading, RunLink, StepCard, VerdictBadge, useAsync } from "../components";
import { Markdown, shortId, when } from "../format";

export function RunPage({ runId }: { runId: string }) {
  const { data, error } = useAsync(() => Promise.all([getRun(runId), listRuns()]), [runId]);
  if (error) return <ErrorBox message={error} />;
  if (!data) return <Loading what="Loading run" />;
  const [detail, runs] = data;
  const run = detail.run;
  const verdict = run.verdict ?? null;

  // Evidence-based root cause (bisect rule): the EARLIEST step whose fork turns this failing run into a pass.
  const forks: RunSummary[] = runs.filter((r) => r.parentRunId === run.runId && r.kind === "fork");
  const passingForks =
    verdict && !verdict.passed
      ? forks.filter((f) => f.verdict === true && f.forkStep).sort((x, y) => (x.forkStep ?? 0) - (y.forkStep ?? 0))
      : [];
  const fixingFork = passingForks[0];
  const otherFixes = passingForks.slice(1);
  const rootStep = fixingFork?.forkStep ?? null;

  return (
    <>
      <nav className="crumbs">
        <a href="#/">Runs</a> / <span>{shortId(run.runId)}</span>
      </nav>
      <header className="run-header">
        <div className="run-title">
          <h2>Run {shortId(run.runId)}</h2>
          <KindBadge run={run} />
          <VerdictBadge verdict={verdict ? verdict.passed : null} />
        </div>
        <div className="muted">
          {run.agentName} · {run.steps.length} steps · {when(run.createdAt)} · {run.status}
          {run.parentRunId && (
            <>
              {" "}· from <RunLink runId={run.parentRunId} />{" "}
              <a className="btn ghost small" href={`#/diff/${run.parentRunId}/${run.runId}`}>Diff vs original</a>
            </>
          )}
        </div>
      </header>

      {run.input && (
        <div className="bubble user">
          <span className="who">Traveller</span>
          {run.input}
        </div>
      )}

      {run.kind === "fork" && run.fork && (
        <div className="banner fork">
          <b>⑂ Forked at step {run.fork.at}.</b> Steps 1–{run.fork.at - 1} were replayed from the recording.{" "}
          {run.fork.toolResult != null && <>Step {run.fork.at}'s tool result was replaced. </>}
          {run.fork.systemPrompt && <>The system prompt was changed from step {run.fork.at} on. </>}
          Everything after ran live; side effects were simulated.
          {run.fork.systemPrompt && (
            <details>
              <summary>New system prompt</summary>
              <pre className="json">{run.fork.systemPrompt}</pre>
            </details>
          )}
        </div>
      )}

      {fixingFork && rootStep && (
        <div className="banner root">
          <b>Root cause: step {rootStep}.</b> It is the earliest step where a single change turns <b>FAIL</b> into{" "}
          <b>PASS</b>, proven by fork <RunLink runId={fixingFork.runId} />.{" "}
          <a className="btn small" href={`#/diff/${run.runId}/${fixingFork.runId}`}>See the diff</a>
          {otherFixes.length > 0 && (
            <div className="also">
              Also fixed later at{" "}
              {otherFixes.map((f, i) => (
                <span key={f.runId}>
                  {i > 0 && ", "}step {f.forkStep} (<RunLink runId={f.runId} />)
                </span>
              ))}
              : those changes work around the bad data, but step {rootStep} is where it went wrong.
            </div>
          )}
        </div>
      )}

      {verdict && (
        <div className="checks">
          {verdict.checks.map((c) => (
            <div className={`check ${c.passed ? "pass" : "fail"}`} key={c.name}>
              <span>{c.passed ? "✓" : "✗"}</span>
              <b>{c.name}</b>
              <span className="muted">{c.message}</span>
            </div>
          ))}
        </div>
      )}

      <div className="timeline">
        {run.steps.map((step) => {
          const tone = step.n === rootStep ? "root-cause" : step.origin === "overridden" ? "changed" : null;
          const note =
            step.n === rootStep ? (
              <>⚠ Root cause: fixing this step makes the checks pass</>
            ) : step.origin === "overridden" ? (
              <>⑂ This result was changed by the fork</>
            ) : step.origin === "simulated" ? (
              <>⚡ Side effect not executed during the fork</>
            ) : null;
          return <StepCard key={step.n} detail={detail} step={step} tone={tone} note={note} />;
        })}
      </div>

      {run.finalAnswer && (
        <div className="bubble agent">
          <span className="who">Agent's final answer</span>
          <Markdown text={run.finalAnswer} />
        </div>
      )}

      {forks.length > 0 && (
        <section className="forks">
          <h3>Forks of this run</h3>
          {forks.map((f) => (
            <div className="fork-row" key={f.runId}>
              <RunLink runId={f.runId} /> <KindBadge run={f} /> <VerdictBadge verdict={f.verdict} />
              <a className="btn ghost small" href={`#/diff/${run.runId}/${f.runId}`}>Diff</a>
            </div>
          ))}
        </section>
      )}
    </>
  );
}
