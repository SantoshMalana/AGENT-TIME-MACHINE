import { useMemo, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import { PLAY_ENABLED, listRuns, type RunSummary } from "../api";
import { ErrorBox, KindBadge, Loading, RunLink, Verdict, useAsync } from "../components";
import { oneLine, when } from "../format";

function Stat({ label, value }: { label: string; value: string | number }) {
  return (
    <div>
      <Box variant="awsui-key-label">{label}</Box>
      <Box fontSize="display-l" fontWeight="bold">
        {value}
      </Box>
    </div>
  );
}

function sum(runs: RunSummary[], key: "modelCallsReplayed" | "tokensReplayed"): number {
  return runs.reduce((total, r) => total + (r[key] ?? 0), 0);
}

export function RunsPage() {
  const { data, error } = useAsync(() => listRuns(true), []);
  const runs = data ?? [];
  const ids = useMemo(() => new Set(runs.map((r) => r.runId)), [runs]);
  const roots = useMemo(() => runs.filter((r) => !r.parentRunId || !ids.has(r.parentRunId)), [runs, ids]);
  const childrenOf = (id: string) =>
    runs.filter((r) => r.parentRunId === id).sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  const [expanded, setExpanded] = useState<RunSummary[] | null>(null);
  const expandedItems = expanded ?? roots.filter((r) => childrenOf(r.runId).length > 0);

  const content = error ? (
    <ErrorBox message={error} />
  ) : !data ? (
    <Loading what="Loading runs" />
  ) : (
    <SpaceBetween size="l">
      <Container header={<Header variant="h2">At a glance</Header>}>
        <ColumnLayout columns={3} variant="text-grid">
          <Stat label="Total runs" value={runs.length} />
          <Stat label="Exact replays" value={runs.filter((r) => r.kind === "replay").length} />
          <Stat label="Forks tried" value={runs.filter((r) => r.kind === "fork").length} />
          <Stat label="Fixes proven (PASS)" value={runs.filter((r) => r.kind === "fork" && r.verdict === true).length} />
          <Stat label="Model calls served from recordings" value={sum(runs, "modelCallsReplayed")} />
          <Stat label="Tokens not spent again" value={sum(runs, "tokensReplayed").toLocaleString("en-IN")} />
        </ColumnLayout>
      </Container>

      <Table<RunSummary>
        variant="container"
        header={
          <Header
            variant="h2"
            counter={`(${runs.length})`}
            description="Originals with their replays and forks nested underneath. Open a run to see every step."
            actions={<Button iconName="refresh" onClick={() => window.location.reload()}>Refresh</Button>}
          >
            Agent runs
          </Header>
        }
        items={roots}
        trackBy="runId"
        expandableRows={{
          getItemChildren: (item) => childrenOf(item.runId),
          isItemExpandable: (item) => childrenOf(item.runId).length > 0,
          expandedItems,
          onExpandableItemToggle: ({ detail }) =>
            setExpanded(
              detail.expanded
                ? [...expandedItems, detail.item]
                : expandedItems.filter((r) => r.runId !== detail.item.runId),
            ),
        }}
        columnDefinitions={[
          { id: "run", header: "Run", cell: (r) => <RunLink runId={r.runId} />, isRowHeader: true },
          { id: "kind", header: "Kind", cell: (r) => <KindBadge run={r} /> },
          {
            id: "checks",
            header: "Checks",
            cell: (r) =>
              r.status === "unchanged" ? (
                <StatusIndicator type="stopped">Data unchanged</StatusIndicator>
              ) : (
                <Verdict verdict={r.verdict} />
              ),
          },
          { id: "steps", header: "Steps", cell: (r) => r.stepCount },
          { id: "created", header: "Created (IST)", cell: (r) => when(r.createdAt) },
          {
            id: "answer",
            header: "Agent's answer",
            cell: (r) =>
              r.status === "unchanged" ? (
                <Box color="text-body-secondary">Stopped early: re-fetched data was identical</Box>
              ) : (
                oneLine(r.finalAnswer, 90)
              ),
            maxWidth: 420,
          },
          {
            id: "actions",
            header: "",
            cell: (r) =>
              r.parentRunId ? (
                <Button variant="inline-link" href={`#/diff/${r.parentRunId}/${r.runId}`}>
                  Diff vs original
                </Button>
              ) : null,
          },
        ]}
        empty={<Box textAlign="center">No runs yet. Push some with atm push --all.</Box>}
        wrapLines
      />
    </SpaceBetween>
  );

  return (
    <ContentLayout
      header={
        <SpaceBetween size="m">
          <Header
            variant="h1"
            actions={
              PLAY_ENABLED ? (
                <Button variant="primary" href="#/playground">
                  Try it yourself
                </Button>
              ) : undefined
            }
            description="Every run below was recorded step by step. Replays re-run a recording exactly, with no model calls and no side effects. Forks go back to one step, change it, and run on live. Pass/fail comes from plain Python checks, not an AI judge."
          >
            Rewind an AI agent. Change one thing. Prove the fix.
          </Header>
          {roots[0]?.input && (
            <Alert type="info" header="The question being debugged">
              {roots[0].input}
            </Alert>
          )}
        </SpaceBetween>
      }
    >
      {content}
    </ContentLayout>
  );
}
