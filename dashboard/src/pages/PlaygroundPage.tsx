import { useMemo, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Form from "@cloudscape-design/components/form";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import Textarea from "@cloudscape-design/components/textarea";
import { PLAYGROUND, PLAY_ENABLED, getQuota, listRuns, play, type RunSummary } from "../api";
import { tourHref } from "../tour";
import { ErrorBox, KindBadge, Loading, RunLink, Verdict, useAsync } from "../components";
import fixtures from "../demo-fixtures.json";
import { oneLine, when } from "../format";
import { myRuns, rememberRun } from "../playground";

const MAX_QUESTION = 400;

const SAMPLES = [
  { label: "Rahul's connection", text: fixtures.defaultQuestion },
  {
    label: "Short version",
    text: "I'm on 12056 arriving New Delhi 19:40 and need to catch 12424 at 20:25. Foggy night. Will I make it?",
  },
  {
    label: "Different traveller",
    text: "This is Priya. Train 12056 gets me to New Delhi at 19:40 (platform 2) and my 12424 to Patna leaves at 20:25 from platform 16. Should I worry about the fog?",
  },
];

function StepCard({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <div>
      <Box variant="awsui-key-label">Step {n}</Box>
      <Box variant="h3" padding={{ top: "xxs", bottom: "xxs" }}>
        {title}
      </Box>
      <Box color="text-body-secondary">{children}</Box>
    </div>
  );
}

export function PlaygroundPage() {
  const [question, setQuestion] = useState(fixtures.defaultQuestion);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { data, error: listError } = useAsync(() => listRuns(true, PLAYGROUND), []);
  const { data: quota } = useAsync(() => getQuota(), []);
  const mine = useMemo(() => new Set(myRuns().map((r) => r.runId)), []);
  const originals = (data ?? []).filter((r) => r.kind === "record").slice(0, 20);

  const trimmed = question.trim();
  const invalid = trimmed.length < 5 || trimmed.length > MAX_QUESTION;

  const ask = async () => {
    setBusy(true);
    setError(null);
    try {
      const run = await play.ask(trimmed);
      rememberRun(run.runId, "Asked Fog Mode");
      window.location.hash = `#/run/${run.runId}`;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  };

  if (!PLAY_ENABLED) {
    return (
      <Alert type="info" header="The playground is turned off for this deployment">
        Browse the recorded runs instead, or run <Box variant="code">atm demo</Box> on your machine.
      </Alert>
    );
  }

  return (
    <ContentLayout
      header={
        <Header
          variant="h1"
          actions={<Button href={tourHref(0)}>Play the story first (no waiting)</Button>}
          description="Ask the Fog Mode agent a question. It runs for real on AWS Lambda and Amazon Bedrock, under Agent Time Machine. Then rewind it, change one step, and find the root cause yourself."
        >
          Try it yourself
        </Header>
      }
    >
      <SpaceBetween size="l">
        <Container header={<Header variant="h2">How to explore</Header>}>
          <ColumnLayout columns={4} variant="text-grid">
            <StepCard n={1} title="Ask">
              The train feed for 12056 is down in the fog tonight. Watch the agent trust the empty data and fail its checks.
            </StepCard>
            <StepCard n={2} title="Replay exactly">
              Re-run the recording with zero model calls. The diff shows it is identical, step for step.
            </StepCard>
            <StepCard n={3} title="Fork here">
              On the tool step for 12056, use the real status. Everything after runs live, and the checks turn PASS.
            </StepCard>
            <StepCard n={4} title="Find root cause">
              Let Agent Time Machine re-fetch each tool step by itself, compare it with a control group that reruns
              the same data, and name the step that caused the failure.
            </StepCard>
          </ColumnLayout>
        </Container>

        <Form
          actions={
            <SpaceBetween direction="horizontal" size="s" alignItems="center">
              {quota && (
                <Box color={quota.visitorLeft > 0 ? "text-body-secondary" : "text-status-error"}>
                  {quota.visitorLeft} of {quota.visitorLimit} runs left today
                </Box>
              )}
              <Button variant="primary" onClick={ask} loading={busy} disabled={invalid || busy || quota?.visitorLeft === 0}>
                Ask the agent
              </Button>
            </SpaceBetween>
          }
          errorText={error ?? undefined}
        >
          <Container header={<Header variant="h2">Ask Fog Mode</Header>}>
            <SpaceBetween size="m">
              <FormField
                label="Traveller's question"
                description="Any wording works. The agent always sees tonight's (simulated) railway data."
                constraintText={`${trimmed.length} / ${MAX_QUESTION} characters`}
                errorText={
                  trimmed.length > MAX_QUESTION
                    ? `Keep it under ${MAX_QUESTION} characters.`
                    : trimmed.length > 0 && trimmed.length < 5
                      ? "Please write at least 5 characters."
                      : undefined
                }
              >
                <Textarea value={question} onChange={({ detail }) => setQuestion(detail.value)} rows={4} disabled={busy} />
              </FormField>
              <SpaceBetween direction="horizontal" size="xs">
                {SAMPLES.map((s) => (
                  <Button key={s.label} disabled={busy} onClick={() => setQuestion(s.text)}>
                    {s.label}
                  </Button>
                ))}
              </SpaceBetween>
              {busy && (
                <StatusIndicator type="loading">
                  Recording a new run: the agent is calling Amazon Bedrock and its tools. This usually takes 10 to 30 seconds.
                </StatusIndicator>
              )}
              <Box variant="small" color="text-body-secondary">
                Runs are public and kept for 180 days; personal data such as phone numbers and emails is scrubbed before
                anything is stored. There is a small daily limit per visitor. The SMS step never sends a real message.
              </Box>
            </SpaceBetween>
          </Container>
        </Form>

        {listError ? (
          <ErrorBox message={listError} />
        ) : !data ? (
          <Loading what="Loading playground runs" />
        ) : (
          <Table<RunSummary>
            variant="container"
            header={
              <Header
                variant="h2"
                counter={`(${originals.length})`}
                description="The latest questions asked by visitors. Open one to replay, fork or find its root cause."
              >
                Recent playground runs
              </Header>
            }
            items={originals}
            trackBy="runId"
            columnDefinitions={[
              {
                id: "run",
                header: "Run",
                cell: (r) => (
                  <SpaceBetween direction="horizontal" size="xxs">
                    <RunLink runId={r.runId} />
                    {mine.has(r.runId) && <Box color="text-status-info">(yours)</Box>}
                  </SpaceBetween>
                ),
                isRowHeader: true,
              },
              { id: "kind", header: "Kind", cell: (r) => <KindBadge run={r} /> },
              { id: "checks", header: "Checks", cell: (r) => <Verdict verdict={r.verdict} /> },
              { id: "root", header: "Root cause", cell: (r) => (r.rootCauseStep ? `Step ${r.rootCauseStep}` : "—") },
              { id: "question", header: "Question", cell: (r) => oneLine(r.input, 80), maxWidth: 360 },
              { id: "created", header: "Created (IST)", cell: (r) => when(r.createdAt) },
            ]}
            empty={<Box textAlign="center">No playground runs yet. Ask the first question above.</Box>}
            wrapLines
          />
        )}
      </SpaceBetween>
    </ContentLayout>
  );
}
