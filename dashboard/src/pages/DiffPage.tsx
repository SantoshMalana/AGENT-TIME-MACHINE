import Box from "@cloudscape-design/components/box";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import { getDiff, getRun, type DiffResult, type DiffRow, type RunDetail } from "../api";
import { useEffect, useState } from "react";
import CopyToClipboard from "@cloudscape-design/components/copy-to-clipboard";
import { ErrorBox, KindBadge, Loading, RunLink, StepKind, Verdict, runVerdict, stepLine, useAsync } from "../components";
import { shortId } from "../format";
import { sharedShare, wordDiff, type Part } from "../wordDiff";

const KIND_WORD = { record: "original", replay: "replay", fork: "fork" } as const;

function useNarrow(maxWidth = 688): boolean {
  const query = `(max-width: ${maxWidth}px)`;
  const [narrow, setNarrow] = useState(() => window.matchMedia?.(query).matches ?? false);
  useEffect(() => {
    const mq = window.matchMedia?.(query);
    if (!mq) return;
    const onChange = () => setNarrow(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [query]);
  return narrow;
}

function Cell({ detail, n }: { detail: RunDetail; n: number | null }) {
  if (n == null) return <Box color="text-status-inactive">—</Box>;
  const step = detail.run.steps.find((s) => s.n === n);
  if (!step) return <Box color="text-status-inactive">?</Box>;
  const { title, preview } = stepLine(detail, step);
  return (
    <div className="diff-cell">
      <SpaceBetween direction="horizontal" size="xs" alignItems="center">
        <Box variant="small" color="text-body-secondary">
          Step {n}
        </Box>
        <StepKind step={step} />
      </SpaceBetween>
      <Box fontWeight="bold">{title}</Box>
      <Box variant="small" color="text-body-secondary">
        {preview}
      </Box>
    </div>
  );
}

const CHANGE_LABEL: Record<DiffRow["kind"], { type: "success" | "warning" | "error" | "info"; label: string }> = {
  same: { type: "success", label: "Same" },
  changed: { type: "warning", label: "Changed" },
  replaced: { type: "error", label: "Different" },
  "only-in-a": { type: "info", label: "Only in A" },
  "only-in-b": { type: "info", label: "Only in B" },
};

function Change({ row }: { row: DiffRow }) {
  const c = row.first ? { type: "error" as const, label: "First divergence" } : CHANGE_LABEL[row.kind];
  return (
    <SpaceBetween size="xxxs">
      <StatusIndicator type={c.type} wrapText={false}>
        {c.label}
      </StatusIndicator>
      {row.note && row.kind !== "same" && (
        <Box variant="small" color="text-body-secondary">
          {row.note}
        </Box>
      )}
    </SpaceBetween>
  );
}

function FailingRules({ detail }: { detail: RunDetail }) {
  const failing = (detail.run.verdict?.checks ?? []).filter((c) => c.passed === false).map((c) => c.name);
  if (failing.length === 0) return null;
  return (
    <Box variant="small" display="block" color="text-status-error">
      failed: {failing.join(", ")}
    </Box>
  );
}

function strip(text: string | null | undefined): string {
  return (text ?? "").replace(/<thinking>[\s\S]*?<\/thinking>/g, "").replace(/\*\*/g, "").trim();
}

/** Both answers with the words that changed highlighted: struck out in A, marked in B. */
function AnswerDiff({ a, b }: { a: RunDetail; b: RunDetail }) {
  const textA = strip(a.run.finalAnswer);
  const textB = strip(b.run.finalAnswer);
  const parts = wordDiff(textA, textB);
  // When the two answers share little, word highlighting is just noise: show them plainly.
  const rewritten = textA !== textB && sharedShare(parts) < 0.5;
  const sideA: Part[] = rewritten ? [{ text: textA, kind: "same" }] : parts;
  const sideB: Part[] = rewritten ? [{ text: textB, kind: "same" }] : parts;
  return (
    <SpaceBetween size="xs">
    {rewritten && (
      <Box variant="small" color="text-body-secondary">
        The answers were rewritten, not edited, so word highlighting is off.
      </Box>
    )}
    <ColumnLayout columns={2}>
      <Container header={<Header variant="h2" description={<><Verdict verdict={runVerdict(a.run)} /> <FailingRules detail={a} /></>}>A · final answer</Header>}>
        <p className="answer-diff">
          {sideA.filter((p) => p.kind !== "added").map((p, i) => (
            <span key={i} className={p.kind === "removed" ? "word-removed" : undefined}>
              {p.text}
            </span>
          ))}
        </p>
      </Container>
      <Container header={<Header variant="h2" description={<><Verdict verdict={runVerdict(b.run)} /> <FailingRules detail={b} /></>}>B · final answer</Header>}>
        <p className="answer-diff">
          {sideB.filter((p) => p.kind !== "removed").map((p, i) => (
            <span key={i} className={p.kind === "added" ? "word-added" : undefined}>
              {p.text}
            </span>
          ))}
        </p>
      </Container>
    </ColumnLayout>
    </SpaceBetween>
  );
}

function Summary({ label, ok, text }: { label: string; ok: boolean; text: string }) {
  return (
    <div>
      <Box variant="awsui-key-label">{label}</Box>
      <StatusIndicator type={ok ? "success" : "error"}>{text}</StatusIndicator>
    </div>
  );
}

export function DiffPage({ a, b }: { a: string; b: string }) {
  const { data, error } = useAsync(() => Promise.all([getDiff(a, b), getRun(a), getRun(b)]), [a, b]);
  if (error) return <ErrorBox message={error} />;
  if (!data) return <Loading what="Comparing runs" />;
  return <DiffView a={a} b={b} data={data} />;
}

function DiffView({ a, b, data }: { a: string; b: string; data: [DiffResult, RunDetail, RunDetail] }) {
  const narrow = useNarrow();
  const [diff, da, db] = data;
  const s = diff.summary;

  return (
    <ContentLayout
      header={
        <Header
          variant="h1"
          description={
            <>
              A = <RunLink runId={a} /> ({KIND_WORD[da.run.kind]}) · B = <RunLink runId={b} /> ({KIND_WORD[db.run.kind]}).
              Steps are aligned like a git diff, on what each model call decided.
            </>
          }
          actions={
            <CopyToClipboard
              variant="button"
              textToCopy={window.location.href.split("?")[0]}
              copyButtonText="Copy link"
              copySuccessText="Link copied"
              copyErrorText="Could not copy the link"
            />
          }
        >
          Where the runs split
        </Header>
      }
    >
      <SpaceBetween size="l">
        <Container>
          <ColumnLayout columns={4} variant="text-grid">
            <Summary
              label="First divergence"
              ok={s.identical}
              text={s.identical ? "Identical runs" : `Step ${s.firstDivergence}`}
            />
            <Summary label="Same tool order" ok={s.sameToolOrder} text={s.sameToolOrder ? "Yes" : "No"} />
            <Summary label="Same final answer" ok={s.sameFinalAnswer} text={s.sameFinalAnswer ? "Yes" : "No"} />
            <div>
              <Box variant="awsui-key-label">Checks</Box>
              <SpaceBetween direction="horizontal" size="s">
                <div>
                  A: <Verdict verdict={runVerdict(da.run)} />
                  <FailingRules detail={da} />
                </div>
                <div>
                  B: <Verdict verdict={runVerdict(db.run)} />
                  <FailingRules detail={db} />
                </div>
              </SpaceBetween>
            </div>
          </ColumnLayout>
        </Container>

        {narrow ? (
          <Container header={<Header variant="h2" counter={`(${diff.rows.length})`}>Aligned steps</Header>}>
            <SpaceBetween size="m">
              {diff.rows.map((r, i) => (
                <div key={i} className={`diff-card${r.first ? " diff-card-first" : ""}`}>
                  <Change row={r} />
                  <div className="diff-card-side">
                    <Box variant="awsui-key-label">A · {shortId(a)}</Box>
                    <Cell detail={da} n={r.a} />
                  </div>
                  <div className="diff-card-side">
                    <Box variant="awsui-key-label">B · {shortId(b)}</Box>
                    <Cell detail={db} n={r.b} />
                  </div>
                </div>
              ))}
            </SpaceBetween>
          </Container>
        ) : (
          <Table<DiffRow & { i: number }>
            variant="container"
            header={<Header variant="h2" counter={`(${diff.rows.length})`}>Aligned steps</Header>}
            items={diff.rows.map((r, i) => ({ ...r, i }))}
            trackBy="i"
            columnDefinitions={[
              {
                id: "a",
                header: (
                  <span>
                    A · {shortId(a)} <KindBadge run={da.run} />
                  </span>
                ),
                cell: (r) => <Cell detail={da} n={r.a} />,
                width: "40%",
              },
              { id: "change", header: "Change", cell: (r) => <Change row={r} />, width: "20%" },
              {
                id: "b",
                header: (
                  <span>
                    B · {shortId(b)} <KindBadge run={db.run} />
                  </span>
                ),
                cell: (r) => <Cell detail={db} n={r.b} />,
                width: "40%",
              },
            ]}
            wrapLines
          />
        )}

        <div id="answers">
          <AnswerDiff a={da} b={db} />
        </div>
      </SpaceBetween>
    </ContentLayout>
  );
}
