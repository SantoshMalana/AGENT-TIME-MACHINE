import { useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import Modal from "@cloudscape-design/components/modal";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import { getRun, type RunDetail } from "./api";
import { canExportTest, download, preferencePair, regressionTest, type PairResult } from "./exporters";

/** "Keep this run": a pytest regression test, and (for prompt fixes) a DPO training pair. */
export function ExportPanel({ detail }: { detail: RunDetail }) {
  const [showTest, setShowTest] = useState(false);
  const [pair, setPair] = useState<PairResult | "loading" | null>(null);
  if (!canExportTest(detail)) return null;
  const run = detail.run;
  const test = regressionTest(detail);
  const isFix = run.kind === "fork" && run.verdict?.passed === true && !!run.parentRunId;

  const openPair = async () => {
    setPair("loading");
    try {
      const original = await getRun(run.parentRunId!);
      setPair(preferencePair(original, detail));
    } catch (err) {
      setPair({ ok: false, reason: err instanceof Error ? err.message : String(err) });
    }
  };

  return (
    <div id="exports">
      <Container
        header={
          <Header
            variant="h2"
            description={
              isFix
                ? "This fork fixed a failure. Keep the fix: as a regression test that replays in CI with no model calls and no credentials, and as training data."
                : "Turn this run into a regression test that replays in CI with no model calls and no credentials."
            }
            actions={
              <SpaceBetween direction="horizontal" size="xs">
                <Button iconName="download" onClick={() => setShowTest(true)}>
                  Export regression test
                </Button>
                {isFix && (
                  <Button iconName="download" onClick={openPair}>
                    Export training pair (DPO)
                  </Button>
                )}
              </SpaceBetween>
            }
          >
            Every fix becomes a test{isFix ? " and training data" : ""}
          </Header>
        }
      >
        <Box color="text-body-secondary">
          Same as <Box variant="code">atm export-test</Box>
          {isFix && (
            <>
              {" "}
              and <Box variant="code">atm export-pairs --format nova</Box>
            </>
          )}{" "}
          on the command line.
        </Box>
      </Container>

      {showTest && (
        <Modal
          visible
          size="large"
          onDismiss={() => setShowTest(false)}
          header={`Regression test: ${test.filename}`}
          footer={
            <Box float="right">
              <SpaceBetween direction="horizontal" size="xs">
                <Button variant="link" onClick={() => setShowTest(false)}>
                  Close
                </Button>
                <Button variant="primary" iconName="download" onClick={() => download(test.filename, test.code, "text/x-python")}>
                  Download {test.filename}
                </Button>
              </SpaceBetween>
            </Box>
          }
        >
          <SpaceBetween size="s">
            <Box color="text-body-secondary">
              The recording is embedded in the file. In CI it replays against your agent code with zero model calls, then
              re-runs the checks. It fails if behaviour changes (the replay diverges at a named step) or the verdict flips.
            </Box>
            <pre className="json code-preview">{test.code.length > 3000 ? `${test.code.slice(0, 3000)}\n… (${test.code.length.toLocaleString("en-US")} characters in total)` : test.code}</pre>
          </SpaceBetween>
        </Modal>
      )}

      {pair && (
        <Modal
          visible
          size="large"
          onDismiss={() => setPair(null)}
          header="Training pair from this fix"
          footer={
            <Box float="right">
              <SpaceBetween direction="horizontal" size="xs">
                <Button variant="link" onClick={() => setPair(null)}>
                  Close
                </Button>
                {pair !== "loading" && pair.ok && (
                  <Button
                    variant="primary"
                    iconName="download"
                    onClick={() => download(`pair_${run.runId.slice(-6)}.jsonl`, JSON.stringify(pair.record) + "\n", "application/jsonl")}
                  >
                    Download JSONL (Nova DPO format)
                  </Button>
                )}
              </SpaceBetween>
            </Box>
          }
        >
          {pair === "loading" ? (
            <StatusIndicator type="loading">Comparing with the original run</StatusIndicator>
          ) : pair.ok ? (
            <SpaceBetween size="m">
              <Box color="text-body-secondary">
                At step {pair.step}, in the same situation (same data, same earlier actions), the original and this fork made
                different decisions. Both were checked by the same deterministic rules. Format: Amazon Nova's preference
                format (bedrock-conversation-2024) for DPO on SageMaker AI.
              </Box>
              <ColumnLayout columns={2}>
                <div>
                  <Box variant="awsui-key-label">Rejected (original)</Box>
                  <pre className="json pair-rejected">{pair.rejected}</pre>
                </div>
                <div>
                  <Box variant="awsui-key-label">Preferred (this fork)</Box>
                  <pre className="json pair-chosen">{pair.chosen}</pre>
                </div>
              </ColumnLayout>
            </SpaceBetween>
          ) : (
            <Alert type="info" header="No training pair from this fork">
              {pair.reason}
            </Alert>
          )}
        </Modal>
      )}
    </div>
  );
}
