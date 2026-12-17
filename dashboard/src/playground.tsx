// Playground controls: replay, fork a step, and find the root cause, on the real agent in AWS.

import { useEffect, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import FormField from "@cloudscape-design/components/form-field";
import Header from "@cloudscape-design/components/header";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Textarea from "@cloudscape-design/components/textarea";
import ButtonDropdown from "@cloudscape-design/components/button-dropdown";
import { PLAYGROUND, PLAY_ENABLED, PROJECT, getRunStatus, play, type RunDetail, type Step } from "./api";
import fixtures from "./demo-fixtures.json";
import { toolArgs, toolResult } from "./format";

const MAX_EDIT = 4000;

// Just the added rules, so "Add the fog rule" can append them to whatever is in the editor.
const FOG_RULE = fixtures.staleDataRulePrompt.slice(fixtures.staleDataRulePrompt.indexOf("Fog rule:")).trim();

// Quick what-ifs for train 12056's status, so you can explore without writing JSON.
const STATUS_PRESETS: { id: string; label: string; value: Record<string, unknown> }[] = [
  { id: "real", label: "Real status (95 min late)", value: fixtures.realStatus12056 },
  {
    id: "late30",
    label: "30 min late",
    value: { ...fixtures.realStatus12056, status: "running late", delay_minutes: 30, expected_arrival: "20:10", last_update: "18:40" },
  },
  {
    id: "cancelled",
    label: "Cancelled",
    value: { ...fixtures.realStatus12056, status: "cancelled", delay_minutes: null, expected_arrival: null, last_update: "18:35" },
  },
  {
    id: "ontime",
    label: "On time (fresh)",
    value: { ...fixtures.realStatus12056, status: "on time", delay_minutes: 0, expected_arrival: "19:40", last_update: "18:42" },
  },
];
const MY_RUNS = "atm-my-runs";

export function rememberRun(runId: string, label: string): void {
  try {
    const list = myRuns().filter((r) => r.runId !== runId);
    list.unshift({ runId, label, at: new Date().toISOString() });
    window.localStorage.setItem(MY_RUNS, JSON.stringify(list.slice(0, 30)));
  } catch {
    /* storage unavailable: the run is still public in the playground list */
  }
}

export function myRuns(): { runId: string; label: string; at: string }[] {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(MY_RUNS) ?? "[]");
    return Array.isArray(parsed) ? parsed.filter((r) => r && typeof r.runId === "string") : [];
  } catch {
    return [];
  }
}

/** Whether the playground can act on this run (only the built-in demo agent, only public runs). */
export function canPlay(detail: RunDetail): boolean {
  const project = detail.meta?.projectId ?? PROJECT;
  return PLAY_ENABLED && detail.run.agentName === "fog-mode" && (project === PROJECT || project === PLAYGROUND);
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

function systemPromptOf(detail: RunDetail, step: Step): string {
  const blob = detail.blobs[step.requestBlob];
  const prompt = blob?.system_prompt;
  if (typeof prompt === "string") return prompt;
  // Strands sends the system prompt as content blocks: [{text: "..."}]
  if (Array.isArray(prompt)) return prompt.map((b: any) => (typeof b?.text === "string" ? b.text : "")).join("\n");
  return "";
}

/** "Fork here" dialog: edit one tool result (tool step) or the system prompt from this step on (model step). */
export function ForkModal({ detail, step, onDismiss }: { detail: RunDetail; step: Step; onDismiss: () => void }) {
  const isTool = step.type === "tool";
  const original = isTool ? JSON.stringify(toolResult(detail, step), null, 2) : systemPromptOf(detail, step);
  const [text, setText] = useState(original);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const args = isTool ? toolArgs(detail, step) : {};
  const realStatusFits = isTool && step.name === "get_train_status" && String(args.train_number ?? "") === "12056";

  let parseError: string | null = null;
  let parsed: unknown = undefined;
  if (isTool) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parseError = "This must be valid JSON, for example {\"status\": \"on time\"}.";
    }
  }
  const tooLong = text.length > MAX_EDIT;
  const unchanged = text.trim() === original.trim();
  const invalid = !!parseError || tooLong || unchanged || !text.trim();

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const change = isTool ? { toolResult: parsed } : { systemPrompt: text };
      const fork = await play.fork(detail.run.runId, step.n, change);
      rememberRun(fork.runId, `Fork at step ${step.n}`);
      window.location.hash = `#/diff/${detail.run.runId}/${fork.runId}`;
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };

  return (
    <Modal
      visible
      size="large"
      onDismiss={() => !busy && onDismiss()}
      header={isTool ? `Fork at step ${step.n}: change what ${step.name} returned` : `Fork at step ${step.n}: change the system prompt`}
      footer={
        <Box float="right">
          <SpaceBetween direction="horizontal" size="xs">
            <Button variant="link" disabled={busy} onClick={onDismiss}>
              Cancel
            </Button>
            <Button variant="primary" loading={busy} disabled={invalid} onClick={submit}>
              Fork and run live
            </Button>
          </SpaceBetween>
        </Box>
      }
    >
      <SpaceBetween size="m">
        <Box color="text-body-secondary">
          {step.n === 1 ? "" : step.n === 2 ? "Step 1 is replayed from the recording at no cost. " : `Steps 1 to ${step.n - 1} are replayed from the recording at no cost. `}
          {isTool
            ? `Step ${step.n} returns your data instead of the recorded result.`
            : `Model calls from step ${step.n} on use your system prompt.`}{" "}
          Everything after runs live on Amazon Bedrock; the SMS is simulated, never sent. The checks then decide PASS or FAIL.
        </Box>
        <FormField
          label={isTool ? "New tool result (JSON)" : "System prompt"}
          errorText={parseError ?? (tooLong ? `Keep it under ${MAX_EDIT} characters.` : undefined)}
          constraintText={unchanged ? "Change something to fork." : `${text.length} / ${MAX_EDIT} characters`}
          secondaryControl={
            <SpaceBetween size="xs">
              {realStatusFits && (
                <Button onClick={() => setText(JSON.stringify(fixtures.realStatus12056, null, 2))}>Use the real status</Button>
              )}
              {realStatusFits && (
                <ButtonDropdown
                  items={STATUS_PRESETS.map((p) => ({ id: p.id, text: p.label }))}
                  onItemClick={({ detail: d }) => {
                    const preset = STATUS_PRESETS.find((p) => p.id === d.id);
                    if (preset) setText(JSON.stringify(preset.value, null, 2));
                  }}
                >
                  Try a what-if
                </ButtonDropdown>
              )}
              {!isTool && (
                <Button
                  disabled={text.includes("Fog rule:")}
                  onClick={() => setText((t) => `${t.trimEnd()}\n\n${FOG_RULE}`)}
                >
                  Add the fog rule
                </Button>
              )}
              {isTool && (
                <Button disabled={!!parseError} onClick={() => setText(JSON.stringify(parsed, null, 2))}>
                  Format JSON
                </Button>
              )}
              <Button variant="link" disabled={unchanged} onClick={() => setText(original)}>
                Reset to recorded
              </Button>
            </SpaceBetween>
          }
        >
          <Textarea value={text} onChange={({ detail: d }) => setText(d.value)} rows={isTool ? 12 : 14} spellcheck={false} disabled={busy} />
        </FormField>
        {realStatusFits && (
          <Box variant="small" color="text-body-secondary">
            "Use the real status" fills in what the railway reported later that evening: 12056 was 95 minutes late, arriving
            at 21:15.
          </Box>
        )}
        {!isTool && (
          <Box variant="small" color="text-body-secondary">
            "Add the fog rule" appends two rules to your prompt: treat an empty or stale status as unknown, and only recommend
            trains the tools returned.
          </Box>
        )}
        {busy && <StatusIndicator type="loading">Running the fork live on Amazon Bedrock. This usually takes 10 to 30 seconds.</StatusIndicator>}
        {error && (
          <Alert type="error" header="The fork did not run">
            {error}
          </Alert>
        )}
      </SpaceBetween>
    </Modal>
  );
}

/** Panel on the run page: replay exactly, find the root cause, and how to fork. */
export function PlayPanel({ detail, onChanged }: { detail: RunDetail; onChanged: () => void }) {
  const run = detail.run;
  const isPlayground = detail.meta?.projectId === PLAYGROUND;
  const failing = run.verdict?.passed === false;
  const [busy, setBusy] = useState<"replay" | "bisect" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [searching, setSearching] = useState(detail.meta?.bisectStatus === "running");
  const [progress, setProgress] = useState<string | null>(null);

  // Poll while a root-cause search runs (it is an async Lambda job).
  useEffect(() => {
    if (!searching) return;
    let alive = true;
    const started = Date.now();
    const tick = async () => {
      if (!alive) return;
      try {
        const fresh = await getRunStatus(run.runId);
        const status = fresh.meta?.bisectStatus;
        if (fresh.meta?.bisectProgress) setProgress(fresh.meta.bisectProgress);
        // Finished when the status says so, or when a root cause is already indexed.
        if ((status && status !== "running") || fresh.rootCauseStep != null) {
          setSearching(false);
          if (status === "failed") setError(fresh.meta?.bisectError || "The root-cause search failed. Please try again.");
          else if (status === "nothing") setError(fresh.meta?.bisectError || "No step's data explains this failure.");
          else onChanged();
          return;
        }
      } catch {
        /* transient: keep polling */
      }
      if (Date.now() - started > 5 * 60 * 1000) {
        setSearching(false);
        setError("The root-cause search is taking longer than expected. Refresh this page in a minute.");
        return;
      }
      window.setTimeout(tick, 3000);
    };
    const first = window.setTimeout(tick, 3000);
    return () => {
      alive = false;
      window.clearTimeout(first);
    };
  }, [searching, run.runId, onChanged]);

  if (run.status !== "completed") return null;

  const replay = async () => {
    setBusy("replay");
    setError(null);
    try {
      const result = await play.replay(run.runId);
      rememberRun(result.runId, "Replay");
      window.location.hash = `#/diff/${run.runId}/${result.runId}`;
    } catch (err) {
      setError(errorText(err));
      setBusy(null);
    }
  };

  const bisect = async () => {
    setBusy("bisect");
    setError(null);
    try {
      await play.bisect(run.runId);
      setSearching(true);
    } catch (err) {
      setError(errorText(err));
    }
    setBusy(null);
  };

  const canBisect = isPlayground && failing && !run.bisect;

  return (
    <Container
      header={
        <Header
          variant="h2"
          description="These buttons run the real agent on AWS Lambda and Amazon Bedrock. Results are saved as new public runs."
          actions={
            <SpaceBetween direction="horizontal" size="xs">
              <Button onClick={replay} loading={busy === "replay"} disabled={busy !== null || searching}>
                Replay exactly
              </Button>
              {canBisect && (
                <Button variant="primary" onClick={bisect} loading={busy === "bisect"} disabled={busy !== null || searching}>
                  Find root cause
                </Button>
              )}
            </SpaceBetween>
          }
        >
          Try it on this run
        </Header>
      }
    >
      <SpaceBetween size="s">
        <Box>
          <b>Replay exactly</b> re-runs this recording with zero model calls and no side effects, then shows the diff (it
          should be identical). <b>Fork here</b>, on any step in the timeline below, goes back to that step, lets you change
          its data or the system prompt, and runs the rest live.
          {canBisect && (
            <>
              {" "}
              <b>Find root cause</b> re-fetches each tool step with today's data, reruns the agent 4 times, compares with 4
              reruns of the same data, and names the step that turns FAIL into PASS. It uses 8 of your daily runs.
            </>
          )}
        </Box>
        {busy === "replay" && <StatusIndicator type="loading">Replaying from the recording</StatusIndicator>}
        {searching && (
          <Alert type="info" header="Searching for the root cause">
            <SpaceBetween size="xs">
              <StatusIndicator type="loading">
                Re-fetching each tool step with today's data, rerunning the agent on Amazon Bedrock, and rerunning the same
                data as a control group. This takes about a minute; the results appear here when it finishes.
              </StatusIndicator>
              {progress && (
                <Box variant="code" color="text-body-secondary">
                  {progress}
                </Box>
              )}
            </SpaceBetween>
          </Alert>
        )}
        {error && (
          <Alert type="error" dismissible onDismiss={() => setError(null)} header="That did not work">
            {error}
          </Alert>
        )}
      </SpaceBetween>
    </Container>
  );
}

/** Button for a timeline step. */
export function ForkHereButton({ step, onFork }: { step: Step; onFork: (step: Step) => void }) {
  if (step.effectClass === "effect") return null; // a side effect's result cannot fix anything upstream
  return (
    <Button variant="inline-link" onClick={() => onFork(step)} ariaLabel={`Fork at step ${step.n}`}>
      Fork here
    </Button>
  );
}
