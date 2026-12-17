import { useMemo, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Cards from "@cloudscape-design/components/cards";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Header from "@cloudscape-design/components/header";
import SegmentedControl from "@cloudscape-design/components/segmented-control";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";
import Toggle from "@cloudscape-design/components/toggle";
import { PLAY_ENABLED, listRuns, type RunSummary } from "../api";
import { ErrorBox, KindBadge, Loading, RunLink, Verdict, formatNumber, useAsync, useNarrow } from "../components";
import { oneLine, when } from "../format";
import { tourHref } from "../tour";

const STORIES: Record<string, { label: string; who: string }> = {
  "fog-mode": { label: "Fog Mode", who: "Rahul asks if he will make his train connection on a foggy night" },
  "blanket-run": { label: "Blanket Run", who: "A coordinator sends blankets to night shelters on the coldest night" },
};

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

const isTrial = (r: RunSummary) => (r.purpose ?? "").startsWith("bisect");

function Checks({ run }: { run: RunSummary }) {
  return <Verdict verdict={run.verdict} status={run.status} />;
}

export function RunsPage() {
  const { data, error } = useAsync(() => listRuns(true), []);
  const narrow = useNarrow();
  const [story, setStory] = useState("all");
  const [hideTrials, setHideTrials] = useState(true);
  const all = data ?? [];
  const runs = useMemo(
    () => all.filter((r) => (story === "all" || r.agentName === story) && !(hideTrials && isTrial(r))),
    [all, story, hideTrials],
  );
  const ids = useMemo(() => new Set(runs.map((r) => r.runId)), [runs]);
  const roots = useMemo(() => runs.filter((r) => !r.parentRunId || !ids.has(r.parentRunId)), [runs, ids]);
  const childrenOf = (id: string) =>
    runs.filter((r) => r.parentRunId === id).sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  const [expanded, setExpanded] = useState<RunSummary[] | null>(null);
  const expandedItems = expanded ?? roots.filter((r) => childrenOf(r.runId).length > 0);
  const trials = all.filter((r) => isTrial(r) && (story === "all" || r.agentName === story)).length;
  const agents = [...new Set(all.map((r) => r.agentName ?? ""))].filter((a) => STORIES[a]);

  const filters = (
    <SpaceBetween direction="horizontal" size="m" alignItems="center">
      {agents.length > 1 && (
        <SegmentedControl
          selectedId={story}
          onChange={({ detail }) => setStory(detail.selectedId)}
          label="Story"
          options={[{ id: "all", text: "All stories" }, ...agents.map((a) => ({ id: a, text: STORIES[a].label }))]}
        />
      )}
      <Toggle checked={hideTrials} onChange={({ detail }) => setHideTrials(detail.checked)}>
        Hide root-cause trials ({trials})
      </Toggle>
    </SpaceBetween>
  );

  const header = (
    <Header
      variant="h2"
      counter={`(${runs.length})`}
      description={
        story !== "all" && STORIES[story]
          ? `${STORIES[story].label}: ${STORIES[story].who}.`
          : "Originals with their replays and forks nested underneath. Open a run to see every step."
      }
      actions={
        <Button iconName="refresh" onClick={() => window.location.reload()}>
          Refresh
        </Button>
      }
    >
      Agent runs
    </Header>
  );

  const content = error ? (
    <ErrorBox message={error} />
  ) : !data ? (
    <Loading what="Loading runs" />
  ) : (
    <SpaceBetween size="l">
      <Container header={<Header variant="h2">At a glance</Header>}>
        <ColumnLayout columns={narrow ? 2 : 3} variant="text-grid">
          <Stat label="Total runs" value={all.length} />
          <Stat label="Exact replays" value={all.filter((r) => r.kind === "replay").length} />
          <Stat label="Forks tried" value={all.filter((r) => r.kind === "fork").length} />
          <Stat label="Fixes proven (PASS)" value={all.filter((r) => r.kind === "fork" && r.verdict === true && !isTrial(r)).length} />
          <Stat label="Model calls served from recordings" value={formatNumber(sum(all, "modelCallsReplayed"))} />
          <Stat label="Tokens not spent again" value={formatNumber(sum(all, "tokensReplayed"))} />
        </ColumnLayout>
      </Container>

      {filters}

      {narrow ? (
        <Cards<RunSummary>
          header={header}
          items={[...runs].sort((a, b) => b.createdAt.localeCompare(a.createdAt))}
          trackBy="runId"
          cardDefinition={{
            header: (r) => (
              <SpaceBetween direction="horizontal" size="xs" alignItems="center">
                <RunLink runId={r.runId} />
                <KindBadge run={r} />
              </SpaceBetween>
            ),
            sections: [
              { id: "checks", header: "Checks", content: (r) => <Checks run={r} /> },
              {
                id: "answer",
                header: "Answer",
                content: (r) => (r.status === "unchanged" ? "Stopped early: re-fetched data was identical" : oneLine(r.finalAnswer, 110)),
              },
            ],
          }}
          cardsPerRow={[{ cards: 1 }]}
          empty={<Box textAlign="center">No runs yet.</Box>}
        />
      ) : (
        <Table<RunSummary>
          variant="container"
          header={header}
          items={roots}
          trackBy="runId"
          expandableRows={{
            getItemChildren: (item) => childrenOf(item.runId),
            isItemExpandable: (item) => childrenOf(item.runId).length > 0,
            expandedItems,
            onExpandableItemToggle: ({ detail }) =>
              setExpanded(
                detail.expanded ? [...expandedItems, detail.item] : expandedItems.filter((r) => r.runId !== detail.item.runId),
              ),
          }}
          columnDefinitions={[
            { id: "run", header: "Run", cell: (r) => <RunLink runId={r.runId} />, isRowHeader: true },
            { id: "kind", header: "Kind", cell: (r) => <KindBadge run={r} /> },
            { id: "story", header: "Story", cell: (r) => STORIES[r.agentName ?? ""]?.label ?? r.agentName ?? "—" },
            { id: "checks", header: "Checks", cell: (r) => <Checks run={r} /> },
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
      )}
    </SpaceBetween>
  );

  return (
    <ContentLayout
      header={
        <Header
          variant="h1"
          actions={
            <SpaceBetween direction="horizontal" size="xs">
              <Button variant="primary" href={tourHref(0)}>
                Play the story (2 min)
              </Button>
              {PLAY_ENABLED && <Button href="#/playground">Try it yourself</Button>}
            </SpaceBetween>
          }
          description="Every run below was recorded step by step on Amazon Bedrock. Replays re-run a recording exactly, with no model calls and no side effects. Forks go back to one step, change it, and run on live. Pass/fail comes from plain Python checks, not an AI judge."
        >
          Rewind an AI agent. Change one thing. Prove the fix.
        </Header>
      }
    >
      {content}
    </ContentLayout>
  );
}
