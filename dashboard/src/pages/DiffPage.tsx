import Box from "@cloudscape-design/components/box";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import { getDiff, getRun, type DiffRow, type RunDetail } from "../api";
import { ErrorBox, KindBadge, Loading, RunLink, StepKind, Verdict, stepLine, useAsync } from "../components";

const KIND_WORD = { record: "original", replay: "replay", fork: "fork" } as const;
import { Markdown, shortId } from "../format";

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
                <span>
                  A: <Verdict verdict={da.run.verdict?.passed ?? null} />
                </span>
                <span>
                  B: <Verdict verdict={db.run.verdict?.passed ?? null} />
                </span>
              </SpaceBetween>
            </div>
          </ColumnLayout>
        </Container>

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

        <ColumnLayout columns={2}>
          <Container header={<Header variant="h2" description={<Verdict verdict={da.run.verdict?.passed ?? null} />}>A · final answer</Header>}>
            <Markdown text={da.run.finalAnswer} />
          </Container>
          <Container header={<Header variant="h2" description={<Verdict verdict={db.run.verdict?.passed ?? null} />}>B · final answer</Header>}>
            <Markdown text={db.run.finalAnswer} />
          </Container>
        </ColumnLayout>
      </SpaceBetween>
    </ContentLayout>
  );
}
