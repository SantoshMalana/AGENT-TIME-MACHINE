import { getDiff, getRun, type RunDetail } from "../api";
import { ErrorBox, KindBadge, Loading, RunLink, VerdictBadge, stepLine, useAsync } from "../components";
import { Markdown, shortId } from "../format";

function Cell({ detail, n }: { detail: RunDetail; n: number | null }) {
  if (n == null) return <div className="cell empty">—</div>;
  const step = detail.run.steps.find((s) => s.n === n);
  if (!step) return <div className="cell empty">?</div>;
  const { title, preview } = stepLine(detail, step);
  return (
    <div className="cell">
      <div className="cell-title">
        <span className="step-n">{n}</span> {title}
      </div>
      <div className="cell-preview">{preview}</div>
    </div>
  );
}

export function DiffPage({ a, b }: { a: string; b: string }) {
  const { data, error } = useAsync(() => Promise.all([getDiff(a, b), getRun(a), getRun(b)]), [a, b]);
  if (error) return <ErrorBox message={error} />;
  if (!data) return <Loading what="Comparing runs" />;
  const [diff, da, db] = data;
  const s = diff.summary;

  return (
    <>
      <nav className="crumbs">
        <a href="#/">Runs</a> / diff <RunLink runId={a} /> vs <RunLink runId={b} />
      </nav>
      <header className="diff-header">
        <h2>Where the runs split</h2>
        <div className="summary">
          {s.identical ? (
            <span className="badge verdict-pass">Identical runs</span>
          ) : (
            <span className="badge verdict-fail">First divergence: step {s.firstDivergence}</span>
          )}
          <span className="badge neutral">Same tool order: {s.sameToolOrder ? "yes" : "no"}</span>
          <span className="badge neutral">Same final answer: {s.sameFinalAnswer ? "yes" : "no"}</span>
        </div>
      </header>

      <div className="diff-cols-head">
        <div>
          A · <RunLink runId={a} /> <KindBadge run={da.run} /> <VerdictBadge verdict={da.run.verdict?.passed ?? null} />
        </div>
        <div />
        <div>
          B · <RunLink runId={b} /> <KindBadge run={db.run} /> <VerdictBadge verdict={db.run.verdict?.passed ?? null} />
        </div>
      </div>
      <div className="diff">
        {diff.rows.map((row, i) => (
          <div className={`diff-row ${row.kind} ${row.first ? "first" : ""}`} key={i}>
            <Cell detail={da} n={row.a} />
            <div className="diff-note">
              {row.first ? <b>◀ first divergence ▶</b> : null}
              <span>{row.note || (row.kind === "same" ? "same" : "")}</span>
            </div>
            <Cell detail={db} n={row.b} />
          </div>
        ))}
      </div>

      <div className="answers">
        <div className="bubble agent">
          <span className="who">A · {shortId(a)} final answer</span>
          <Markdown text={da.run.finalAnswer} />
        </div>
        <div className="bubble agent">
          <span className="who">B · {shortId(b)} final answer</span>
          <Markdown text={db.run.finalAnswer} />
        </div>
      </div>
    </>
  );
}
