import { useCallback, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import Header from "@cloudscape-design/components/header";
import KeyValuePairs from "@cloudscape-design/components/key-value-pairs";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import { getRun, listAllRuns, type RunSummary, type Step } from "../api";
import { ErrorBox, KindBadge, Loading, RunLink, StepSection, Verdict, runVerdict, useAsync } from "../components";
import { Markdown, shortId, when } from "../format";
import { ForkHereButton, ForkModal, PlayPanel, canPlay } from "../playground";

// In the public playground the demo agents' side effects are only printed; recorded elsewhere,
// they may have been real (Amazon SNS), so the note is shown for playground runs only.
const DEMO_AGENTS = new Set(["fog-mode", "blanket-run"]);

function tokens(steps: Step[], replayed: boolean): number {
  return steps
    .filter((s) => s.type === "model" && (s.origin === "replayed") === replayed)
    .reduce((t, s) => t + (s.usage?.totalTokens ?? (s.usage?.inputTokens ?? 0) + (s.usage?.outputTokens ?? 0)), 0);
}

export function RunPage({ runId }: { runId: string }) {
  const [version, setVersion] = useState(0);
  const [forkStep, setForkStep] = useState<Step | null>(null);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const { data, error } = useAsync(
    () => Promise.all([getRun(runId, version > 0), listAllRuns(version > 0)]),
    [runId, version],
  );
  if (error) return <ErrorBox message={error} />;
  if (!data) return <Loading what="Loading run" />;
  const [detail, runs] = data;
  const run = detail.run;
  const verdict = run.verdict ?? null;
  const playable = canPlay(detail);

  // Evidence-based root cause (bisect rule): the EARLIEST step whose fork turns this failing run into a pass.
  const forks: RunSummary[] = runs.filter((r) => r.parentRunId === run.runId && r.kind === "fork");
  const allPassingForks =
    verdict && verdict.passed === false
      ? forks
          .filter((f) => f.verdict === true && f.forkStep && f.purpose !== "bisect-control")
          .sort((x, y) => (x.forkStep ?? 0) - (y.forkStep ?? 0))
      : [];
  // A data root cause is always a tool step; prompt forks are workarounds, not causes.
  const passingForks = allPassingForks.filter((f) => run.steps[(f.forkStep ?? 0) - 1]?.type === "tool");
  const bisect = run.bisect ?? null;
  const bisectRoot = bisect?.rootCause ?? null;
  const fixingFork = passingForks[0];
  const rootStep = bisectRoot?.step ?? fixingFork?.forkStep ?? null;
  // Later fixes (one per step) that are not the root cause, e.g. a prompt change that works around bad data.
  const otherFixes = allPassingForks
    .filter((f) => rootStep != null && (f.forkStep ?? 0) > rootStep && !f.purpose?.startsWith("bisect"))
    .filter((f, i, all) => all.findIndex((g) => g.forkStep === f.forkStep) === i);
  const proofRunId =
    bisectRoot != null
      ? bisect?.candidates.find((c) => c.step === bisectRoot.step)?.trials.find((t) => t.passed)?.runId
      : fixingFork?.runId;

  return (
    <ContentLayout
      header={
        <Header
          variant="h1"
          description={`${run.agentName ?? "agent"} · ${run.steps.length} steps · ${when(run.createdAt)} IST`}
          actions={
            <SpaceBetween direction="horizontal" size="xs">
              {run.parentRunId && <Button href={`#/run/${run.parentRunId}`}>Open original</Button>}
              {run.parentRunId && (
                <Button variant="primary" href={`#/diff/${run.parentRunId}/${run.runId}`}>
                  Diff vs original
                </Button>
              )}
              {proofRunId && (
                <Button variant="primary" href={`#/diff/${run.runId}/${proofRunId}`}>
                  Compare with the proof
                </Button>
              )}
            </SpaceBetween>
          }
        >
          Run {shortId(run.runId)}
        </Header>
      }
    >
      <SpaceBetween size="l">
        {rootStep && (bisectRoot || fixingFork) && (
          <Alert
            type="error"
            header={bisectRoot ? `Root cause: step ${rootStep} (${bisectRoot.tool})` : `Root cause: step ${rootStep}`}
          >
            {bisectRoot ? (
              <>
                Found automatically by <b>atm bisect</b>: when only this step's data is{" "}
                {bisect?.strategy === "remove" ? "taken away" : "re-fetched live"}, the run turns from <b>FAIL</b> into{" "}
                <b>PASS</b> in {bisectRoot.flips} of {bisectRoot.tries} live {bisectRoot.tries === 1 ? "try" : "tries"}
                {bisectRoot.placeboTries ? (
                  <>
                    , while rerunning with the <b>same</b> data passes {bisectRoot.placeboPasses} of {bisectRoot.placeboTries}{" "}
                    (Fisher's exact test, p = {bisectRoot.pValue?.toFixed(3)}). So it is the data, not luck
                  </>
                ) : null}{" "}
                ({bisectRoot.verdict}). The other steps' data was unchanged or made no difference.
              </>
            ) : (
              <>
                It is the earliest step where a single change turns this run from <b>FAIL</b> into <b>PASS</b>, proven
                by fork <RunLink runId={fixingFork!.runId} />.
              </>
            )}
            {otherFixes.length > 0 && (
              <>
                {" "}
                Also fixed later at{" "}
                {otherFixes.map((f, i) => (
                  <span key={f.runId}>
                    {i > 0 && ", "}step {f.forkStep} (<RunLink runId={f.runId} />)
                  </span>
                ))}
                : those changes work around the bad data, but step {rootStep} is where it went wrong.
              </>
            )}
          </Alert>
        )}

        {bisect && !bisectRoot && (bisect.flaky?.length ?? 0) > 0 && (
          <Alert type="warning" header="Flaky failure, not a data problem">
            Rerunning with the same data passes about as often as with fresh data (step {bisect.flaky!.join(", ")}). The
            failure comes from the model's randomness, so fixing one step's data would not reliably fix it.
          </Alert>
        )}

        {bisect?.inconclusive && !bisectRoot && (
          <Alert type="warning" header="Root-cause search was inconclusive">
            {bisect.inconclusive}
          </Alert>
        )}

        {run.kind === "fork" && run.fork && (
          <Alert type="info" header={`Forked at step ${run.fork.at}`}>
            Steps 1–{run.fork.at - 1} were replayed from the recording.{" "}
            {run.fork.toolResult != null && <>Step {run.fork.at}'s tool result was replaced. </>}
            {run.fork.systemPrompt && <>The system prompt was changed from step {run.fork.at} on. </>}
            Everything after ran live against Bedrock; side effects were simulated.
            {run.fork.systemPrompt && (
              <ExpandableSection headerText="New system prompt">
                <pre className="json">{run.fork.systemPrompt}</pre>
              </ExpandableSection>
            )}
          </Alert>
        )}

        {playable && <PlayPanel key={run.runId} detail={detail} onChanged={reload} />}

        <Container header={<Header variant="h2">Run details</Header>}>
          <KeyValuePairs
            columns={4}
            items={[
              { label: "Run ID", value: run.runId },
              { label: "Kind", value: <KindBadge run={run} /> },
              { label: "Checks", value: <Verdict verdict={runVerdict(run)} /> },
              {
                label: "Status",
                value: (
                  <StatusIndicator type={run.status === "completed" ? "success" : run.status === "diverged" ? "error" : "warning"}>
                    {run.status}
                  </StatusIndicator>
                ),
              },
              { label: "Agent", value: run.agentName ?? "—" },
              { label: "Steps", value: run.steps.length },
              {
                label: "Model calls served from recording",
                value: run.steps.filter((s) => s.type === "model" && s.origin === "replayed").length,
              },
              { label: "Original run", value: run.parentRunId ? <RunLink runId={run.parentRunId} /> : "—" },
              { label: "Tokens used live", value: tokens(run.steps, false).toLocaleString("en-IN") },
              { label: "Tokens served from recording", value: tokens(run.steps, true).toLocaleString("en-IN") },
            ]}
          />
        </Container>

        {run.input && (
          <Container header={<Header variant="h2">Traveller's question</Header>}>
            <Box variant="p" fontSize="heading-s">
              {run.input}
            </Box>
          </Container>
        )}

        {verdict && (
          <Table
            variant="container"
            header={<Header variant="h2" description="Plain Python rules over the recorded tool data. No AI judge.">Checks</Header>}
            items={verdict.checks}
            trackBy="name"
            columnDefinitions={[
              {
                id: "result",
                header: "Result",
                cell: (c) =>
                  c.passed === null ? (
                    <StatusIndicator type="stopped" wrapText={false}>N/A</StatusIndicator>
                  ) : c.passed ? (
                    <StatusIndicator type="success" wrapText={false}>Pass</StatusIndicator>
                  ) : (
                    <StatusIndicator type="error" wrapText={false}>Fail</StatusIndicator>
                  ),
                width: 100,
              },
              { id: "name", header: "Rule", cell: (c) => <b>{c.name}</b> },
              { id: "message", header: "Why", cell: (c) => c.message },
            ]}
            wrapLines
          />
        )}

        {bisect && (
          <Table
            variant="container"
            header={
              <Header
                variant="h2"
                description={
                  bisect.strategy === "remove"
                    ? "atm bisect removed one tool result at a time, re-ran the agent live and re-checked. A cause is only named if the effect is specific to one step."
                    : "atm bisect re-fetched one tool result at a time with today's data, re-ran the agent live and re-checked. Each fix is compared with a control group: the same rerun with the original data. A step is confirmed only when fresh data beats the control (Fisher's exact test, p ≤ 0.05)."
                }
              >
                Automatic root-cause search
              </Header>
            }
            items={bisect.candidates}
            trackBy="step"
            columnDefinitions={[
              { id: "step", header: "Step", cell: (c) => c.step, width: 70 },
              { id: "tool", header: bisect.strategy === "remove" ? "Tool result removed" : "Tool re-fetched", cell: (c) => c.tool },
              {
                id: "flips",
                header: bisect.strategy === "remove" ? "Removed: PASS" : "Fresh data: PASS",
                cell: (c) => {
                  const proof = c.trials.find((t) => t.passed) ?? c.trials[0];
                  return (
                    <>
                      {c.flips} of {c.trials.length}
                      {proof && (
                        <>
                          {" "}
                          · <RunLink runId={proof.runId}>view trial</RunLink>
                        </>
                      )}
                    </>
                  );
                },
              },
              {
                id: "control",
                header: "Same data: PASS (control)",
                cell: (c) => {
                  if (!c.placebo || c.placebo.length === 0) return <Box color="text-body-secondary">—</Box>;
                  const run = c.placebo[0];
                  return (
                    <>
                      {c.placeboPasses ?? 0} of {c.placebo.length} · <RunLink runId={run.runId}>view rerun</RunLink>
                    </>
                  );
                },
              },
              {
                id: "p",
                header: "p-value",
                cell: (c) => (c.pValue != null ? c.pValue.toFixed(3) : <Box color="text-body-secondary">—</Box>),
                width: 90,
              },
              {
                id: "verdict",
                header: "Verdict",
                cell: (c) =>
                  c.verdict === "confirmed" ? (
                    <StatusIndicator type="error" wrapText={false}>Root cause</StatusIndicator>
                  ) : c.verdict === "probable" ? (
                    <StatusIndicator type="warning" wrapText={false}>Probable cause</StatusIndicator>
                  ) : c.verdict === "flaky" ? (
                    <StatusIndicator type="warning" wrapText={false}>Flaky (luck)</StatusIndicator>
                  ) : c.verdict === "data unchanged" ? (
                    <StatusIndicator type="stopped" wrapText={false}>Data unchanged</StatusIndicator>
                  ) : (
                    <StatusIndicator type="stopped" wrapText={false}>No effect</StatusIndicator>
                  ),
              },
            ]}
            wrapLines
            footer={
              bisect.untested.length > 0 ? (
                <Box color="text-body-secondary">
                  Steps {bisect.untested.join(", ")} were not tested because the search stopped at the first cause.
                </Box>
              ) : undefined
            }
          />
        )}

        <Container
          header={
            <Header variant="h2" counter={`(${run.steps.length})`} description="Every model call and tool call, in order. Expand a step to see its exact data.">
              Timeline
            </Header>
          }
        >
          <SpaceBetween size="s">
            {run.steps.map((step) => {
              const tone = step.n === rootStep ? "root-cause" : step.origin === "overridden" ? "changed" : null;
              const note =
                step.n === rootStep
                  ? "Fixing this step makes the checks pass"
                  : step.origin === "overridden"
                    ? "This result was changed by the fork"
                    : step.origin === "simulated"
                      ? "Side effect not executed during the fork"
                      : step.effectClass === "effect" && DEMO_AGENTS.has(run.agentName ?? "") && detail.meta?.projectId === "playground"
                        ? "Demo tool: the message is printed to a log, never really sent"
                        : null;
              return (
                <StepSection
                  key={step.n}
                  detail={detail}
                  step={step}
                  tone={tone}
                  note={note}
                  actions={playable && run.status === "completed" ? <ForkHereButton step={step} onFork={setForkStep} /> : null}
                />
              );
            })}
          </SpaceBetween>
        </Container>

        {run.finalAnswer && (
          <Container header={<Header variant="h2">Agent's final answer</Header>}>
            <Markdown text={run.finalAnswer} />
          </Container>
        )}

        {forks.length > 0 && (
          <Table<RunSummary>
            variant="container"
            header={<Header variant="h2" counter={`(${forks.length})`}>Forks of this run</Header>}
            items={forks}
            trackBy="runId"
            columnDefinitions={[
              { id: "run", header: "Fork", cell: (f) => <RunLink runId={f.runId} /> },
              { id: "kind", header: "Changed", cell: (f) => <KindBadge run={f} /> },
              { id: "checks", header: "Checks", cell: (f) => <Verdict verdict={f.verdict} /> },
              {
                id: "diff",
                header: "",
                cell: (f) => (
                  <Button variant="inline-link" href={`#/diff/${run.runId}/${f.runId}`}>
                    Diff
                  </Button>
                ),
              },
            ]}
          />
        )}
      </SpaceBetween>
      {forkStep && <ForkModal detail={detail} step={forkStep} onDismiss={() => setForkStep(null)} />}
    </ContentLayout>
  );
}
