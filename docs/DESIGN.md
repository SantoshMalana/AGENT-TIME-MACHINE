# Agent Time Machine: design notes

This document explains why the system is built the way it is: the decisions, the options that were rejected, one lesson learned the hard way, and the threat model. The README covers what it does and how to use it.

## 1. The problem and the goal

An agent run is a chain of decisions. A model reads some data, calls a tool, reads the result and decides again. When the final answer is wrong, three questions matter:

1. **What exactly happened?** You need every model call and tool result, in order.
2. **Can I see it again?** Model output is not deterministic, so running the agent again usually gives a different story. You need an exact replay.
3. **Which step caused it, and does my fix work?** You need to go back to one step, change it, run on from there, and check the outcome without guessing.

Goal: give Strands agents on Amazon Bedrock `record`, `replay`, `fork`, `diff`, `check` and `bisect`, the way git gives code `log`, `checkout`, `branch`, `diff` and `bisect`, and add two lines of integration code.

Non-goals for this version:

- Being a general tracing or observability product. OpenTelemetry already does that, and Strands already emits it.
- Replaying agents that run tools concurrently, or that depend on wall-clock time inside tools without recording it.
- Judging answers with another model.

## 2. Architecture

```
developer machine                                  AWS (one SAM stack)
-----------------                                  -------------------
Strands agent
  + TimeMachine middleware --> .atm/runs/*.json    S3 (private): bundles/<project>/<run>.json
                              .atm/blobs/<sha>     |             blobs/<sha256>.json
atm CLI: record replay fork diff check bisect      |  S3 event
         demo stats export-test push               v
                                  presigned PUT -> Indexer Lambda --> DynamoDB (single table)
                                                                        ^
Dashboard (React + Cloudscape) on Amplify  --GET-->  HTTP API --> API Lambda
                                           --POST--> HTTP API --> Playground runner Lambda
                                                                   (Strands layer, Bedrock)
```

The library runs inside the developer's process and does not depend on AWS. The cloud side is optional. It is for sharing runs, browsing them, and the public playground.

## 3. Decisions

### 3.1 Where to intercept: Strands middleware stages

| Option | Why not |
|---|---|
| Monkeypatch the Bedrock client | Breaks with SDK updates, sees only HTTP bodies, cannot intercept tools. |
| HTTP proxy in front of Bedrock | Same problems, plus TLS and credential handling. |
| OpenTelemetry spans | Read-only: you can see a run but cannot replay it or change it. |
| **Strands `InvokeModelStage` / `ExecuteToolStage` middleware (chosen)** | A supported extension point. One handler can record, short-circuit (replay) or replace (fork) a model call or a tool call. |

A wrapped handler can yield the recorded `ModelStopReason` or `ToolResultEvent` without calling the real model or tool. That single feature makes replay and fork possible.

Two behaviours of Strands shaped the code:

- **Tool-stage exceptions are swallowed** by the tool executor and become error results. A deliberate stop raised there (for example "refreshed data is unchanged") never reaches the caller. So the stop is recorded on the run, and raised at the next model call.
- **Exceptions after a tool cycle are wrapped** in `EventLoopException`. The session helper treats a wrapped exception as an expected stop only when the run's own status says so (`diverged`, `unchanged`). Any other exception still surfaces.

Tools run one at a time with `SequentialToolExecutor`. With Strands' default concurrent executor, tool events interleave and the step order changes from run to run, so a recording cannot replay in order. When the TimeMachine is installed on an agent that uses another executor, it switches the agent to the sequential one and logs a warning.

### 3.2 Exact replay: what is hashed and how calls are matched

Each model request is reduced to the parts that decide the answer, and hashed (SHA-256 of canonical JSON). The hash covers:

- each message's role and content;
- the system prompt;
- the tool specs, including tool docstrings (they are part of the prompt);
- the tool choice;
- a model fingerprint: the provider class name plus `model_id`, `temperature`, `top_p`, `max_tokens` and stop sequences.

It leaves out values that change on every run without changing the answer: Strands' random `tracking_id`, per-message timing `metadata`, client objects and regions.

**Matching rules:**

- Model calls are matched by **position and hash**. Position alone would replay a different conversation without noticing. Hash alone would mix up two identical requests that appear at different points.
- Tool calls are matched by **toolUseId**, because the recorded model response contains the toolUseIds that the replayed tools must answer.
- The replay cursor moves forward **only after a step succeeds**. A Strands retry of the same step therefore matches the same recording.
- A mismatch stops the run with `diverged at step N`, the reason, and both hashes. A replay that quietly calls the real model is the worst failure mode a time machine can have, so a mismatch always stops.

A useful consequence: a recording made with the real `BedrockModel` replays with a `BedrockModel` object that has **no AWS credentials**, because no call reaches Bedrock. `atm export-test` builds on this (section 3.9).

### 3.3 Fork semantics

A fork of run R at step N:

- serves steps 1 to N-1 from R's recording, at no cost;
- changes step N in one of three ways:
  - a new tool result;
  - a new system prompt, used for every model call from N on;
  - `refresh`: re-run the tool live with the same arguments;
- runs everything after step N live.

Tools are classed as `read` (an allowlist given by the developer) or `effect` (everything else). After the fork point, effect tools are **simulated**: the call is recorded but never executed. An unlisted tool is treated as an effect, because it is safer to skip a read than to repeat a payment, an SMS or a booking.

To make this visible rather than claimed, the demo agents' effects can be real: with `ATM_ALERT_TOPIC_ARN` set, Fog Mode's alert and Blanket Run's dispatch publish to an **Amazon SNS** topic (the stack creates it). `atm demo` counts what was really sent: 1 by the recording, 0 by three replays, 0 by the fork. The playground Lambda never receives the topic, so the public cannot trigger messages.

### 3.4 Storage: content-addressed blobs

Payloads (requests, responses, tool results) are stored once, under the SHA-256 of their canonical JSON. A run file holds only the step metadata and blob digests. A replay or fork shares almost every payload with its source run. In the Fog Mode demo (`atm demo`), 244 payload references point to 97 unique files, 48% less storage. The same digests make S3 uploads idempotent: `atm push` asks the API which blobs are missing and uploads only those.

### 3.5 Privacy: scrub before hashing and storing

Values are replaced with stable placeholders such as `<EMAIL_1>` **before** they are hashed or written. The scrubber covers:

- email addresses and phone numbers;
- card numbers (Luhn-checked), Aadhaar and PAN numbers;
- AWS access keys, JWTs, bearer tokens and `sk-` style keys.

Scrubbing happens on the developer's machine, so the cloud never receives the raw values. The placeholders are stable within a run, so replay hashes still match. When a run is pushed or exported, machine-local details are also dropped: the working directory, and the absolute interpreter path in the command.

### 3.6 Pass/fail: plain Python checks, not an AI judge

A check is a function `check_*(run) -> bool | (bool, message)` over a read-only `RunView`: the tool calls, their parsed results, and the final answer. A check may also return `None` ("not applicable", for example no train was looked up); the run passes when every applicable check passes, and a run where nothing applies is reported as not applicable rather than as a pass. The checks are deterministic, cost nothing, and can be reviewed like any other code. An AI judge would bring back the non-determinism that replay exists to remove. A check that crashes counts as a failed check and shows the reason.

### 3.7 Diff

Two runs are aligned with `difflib` on **decision signatures**, for example `model→tools[get_train_status]` or `tool:get_train_status(args-hash)`. The diff reports:

- `same`: the same decision with the same payload;
- `changed`: the same decision with a different result or wording;
- `replaced`: a different decision at this point;
- `only-in-a` / `only-in-b`: a step that appears in one run only.

It also names the first divergence. A tool result's `contentHash` leaves out the toolUseId. Without that, a live fork, which gets new toolUseIds, would show identical data as "changed".

### 3.8 Bisect, and the lesson behind it

`atm bisect` tries one change per tool step and re-runs the checks, to find the step whose data caused the failure.

**First version, "remove":** replace one tool result with "data unavailable" and run on live. On the real Nova model, *every* step flipped FAIL to PASS (steps 2, 3 and 5, three times out of three each). The reason: when any data is missing, a careful model hedges, and hedging passes the "no false confidence" check. The experiment measured how the model reacts to missing data. It did not locate the bad data. Reporting "step 2" from that result would have been a confident wrong answer, the same bug the demo is about.

**Second version, "refresh" (the default):** re-fetch only one step's data live and run on. If the fresh data is byte-identical to the recording, the run stops right away and the step is marked `data unchanged`. That data cannot explain the failure, and stopping early costs nothing. On real Nova this gives:

- step 2 `confirmed` (3 of 3 tries flip to PASS);
- steps 3 and 5 `data unchanged`.

That is a specific, testable answer.

**Specificity rule:** `remove` is still available, but it now tests every step, and it reports **inconclusive** when every tested step flips. A cause that is not specific to one step is not a root cause.

**The formal names.** Refresh is a *surgical* intervention in Pearl's sense: it sets one variable, the step's data, to its actual true value and holds everything upstream fixed (replay). Remove is a *fat-handed* intervention: it changes the data and also tells the model that data is missing, which by itself changes behaviour. The same confound is known in feature attribution, where erasing inputs creates out-of-distribution inputs (ROAR, Hooker et al. 2019).

**Third version, a control group.** "3 of 3 forks passed" still has a hole: maybe a plain rerun would have passed too, because the steps after the fork run live and the model is not deterministic. So for every step that flips, bisect also runs the same fork with the step's **original** data (a placebo, as in ReplayRCA's scoring) the same number of times, and compares the two groups with Fisher's exact test (one-sided, exact, valid for tiny samples):

| Fresh data passes | Control passes | p | Verdict |
|---|---|---|---|
| 3/3 | 0/3 | 0.05 | confirmed |
| 4/4 | 0/4 | 0.014 | confirmed |
| 2/2 | 0/2 | 0.17 | probable (not enough evidence yet) |
| 3/3 | 3/3 | 1.0 | **flaky**: the failure is model randomness, not this step's data |

Verdicts: `confirmed` (p ≤ 0.05 against the control), `probable` (most tries flip but the evidence is not significant), `flaky` (the control passes as often), `no effect`, `data unchanged`. Without a control (`--no-control`) the older rule applies: every try flips means confirmed. The control costs as many extra live runs as the tries, and only for steps that flipped. The default is 4 + 4 (p = 0.014), so a confirmed cause is not sitting exactly on the 0.05 line; the playground uses the same, and the dashboard shows the search's progress while it runs.

### 3.9 Regression tests from recordings

`atm export-test` copies one run and its blobs into a fixture folder, and writes a pytest file that calls `atm.testing.replay_and_check`. In CI the test:

1. replays the recording against today's agent code, with no model calls and no credentials;
2. requires the replay to be identical;
3. re-runs the checks and compares the result with the expected verdict.

It fails when behaviour changes, for example when a prompt or tool docstring is edited (the replay diverges at a named step), or when a fixed bug comes back (the verdict flips). The repo ships two such tests built from real Bedrock (Nova) runs: the bug reproduced, and the fix that keeps it fixed.

### 3.10 Preference pairs from fixes

A fork that turns a failing run into a passing one is evidence of a better behaviour, and `atm export-pairs` turns it into training data. The subtle part is what counts as a *pair*: DPO-style training needs the **same situation** with a preferred and a non-preferred decision.

- **Prompt forks qualify.** The fork and the original saw the same data. `export-pairs` walks the shared model steps from the fork point and finds the first one where the same situation led to a different decision. "Same situation" means every user and tool message and every earlier tool call match, ignoring toolUseIds and the model's own wording, which differ on every live run. The context uses the **original** system prompt, so the pair teaches the model to behave as if the rule were present (context distillation). Chosen is the fork's decision; rejected is the original's.
- **Data forks are skipped, with the reason.** The model saw different data, so its better answer is a better outcome, not a better decision.

On our real Nova recordings this yields one pair: at step 6, with the same stale status, the original answered "you will make your connection comfortably" and the prompt fork said it could not confirm and searched for the next train. Output formats: generic (prompt, chosen, rejected) and Amazon Nova's DPO format (`bedrock-conversation-2024`, last turn with `preferred` and `non-preferred` candidates; tool calls written as text).

### 3.11 Cloud design

- **Presigned uploads.** The API Lambda never handles payload bytes. It checks the key, returns presigned PUT URLs for the missing blobs and the bundle, and the CLI uploads straight to S3. This avoids the API Gateway body limit and Lambda payload costs.
- **The S3 event triggers the indexer.** Indexing is idempotent: put the run item, then batch-write the step items. A re-push or a duplicate event changes nothing. Malformed bundles are logged and skipped, so S3's async retries cannot loop forever.
- **Single DynamoDB table:**
  - `PK=PROJECT#<p>`, `SK=RUN#<createdAt>#<runId>`: list a project's runs, newest first, with cursor paging.
  - `PK=RUN#<runId>`, `SK=STEP#0001`: a run's steps.
  - `GSI1PK=RUN#<runId>`: find a run's metadata from its id alone.
  - `PK=QUOTA`: playground counters, removed by a TTL on `expiresAt`.
- **Keys.** `atm cloud keygen` creates a random key on the developer's machine. Only its SHA-256 is a stack parameter, and requests are compared in constant time. Reads of public projects (`demo`, `playground`) need no key, which is why the dashboard can ship without one.
- **Response cap.** Run detail responses over about 5.5 MB return 413 with a hint, instead of failing at the Lambda limit.

### 3.12 The public playground

Judges and visitors can run the agent from the browser. Because these routes are public and call a paid model, the design is defensive:

- **Only the built-in Fog Mode agent ever runs.** Visitors send a question, a run id, a step number and a tool result or system prompt. They never send code.
- **Inputs are size-limited**: a question of 5 to 400 characters, an edit of at most 4,000 characters, and run ids checked by regex. Visitors can fork only runs in public projects.
- **Quotas in DynamoDB**, using atomic conditional `ADD` counters, charged only after a request passes validation (a refused request costs nothing):
  - a per-visitor daily limit, keyed on a hash of the source IP with the date as salt (the raw IP is never stored);
  - a global daily limit;
  - a bisect costs 8 units (4 tries plus 4 control reruns), and a replay costs nothing because it makes no model calls;
  - `GET /v1/play/quota` tells the page how many runs a visitor has left, before they click.
- **API Gateway throttles** each playground route on top of the quotas.
- **Bisect runs asynchronously.** The route returns 202, and the Lambda invokes itself with `InvocationType=Event`, because a bisect takes longer than the 30-second HTTP API limit. The dashboard polls `meta.bisectStatus`.
- **Strands is in a Lambda layer** used only by the runner, so the read-only API and the indexer stay small and start fast.
- **Playground results go to their own public `playground` project**, so the curated `demo` story stays clean.

### 3.13 Dashboard

React, Vite and TypeScript, using **Cloudscape**, the AWS design system: it looks like an AWS console, and it handles accessibility and dark mode. It uses hash routing, because Amplify static hosting has no rewrite rules. Library code is a separate chunk, so it stays cached between deploys. The dashboard has no key and no state on a server; "your runs" is a per-browser convenience in `localStorage`.

## 4. Data model (run file, `atm.run/v1`)

```
run:  runId, kind (record|replay|fork), parentRunId, forkStep, fork{at, toolResult, systemPrompt, refresh},
      agentName, status (completed|incomplete|diverged|unchanged), createdAt, endedAt, input, finalAnswer,
      steps[], verdict{passed, checks[]}, purpose (bisect), bisect{strategy, candidates[], rootCause},
      divergence{step, reason}, scrubbed{kind: count}, env{python, strands, atm, agentCodeHash, lockfileHash}
step: n, type (model|tool), origin (live|replayed|overridden|simulated|live-after-fork|refreshed),
      signature, requestHash, requestBlob, responseBlob | resultBlob, name, toolUseId, argsHash,
      effectClass (read|effect), contentHash, stopReason, usage, latencyMs
```

## 5. Threat model

**Assets:**

- the developer's prompts and tool data, which may contain personal data;
- the AWS account and its bill;
- the API key;
- the integrity of recorded runs, because a fake "proof" of a fix would be harmful.

| Threat | Mitigation |
|---|---|
| Personal data or secrets leave the machine inside recordings | Scrubbing before hashing and storage; local paths dropped on push and export; `.atm/` is git-ignored |
| API key leaks from the repo or the dashboard | Only the SHA-256 is deployed; `samconfig.toml` is git-ignored; the dashboard ships no key and reads only public projects |
| Someone pushes runs or reads private projects | Writes and private reads need the key (constant-time compare); public projects are an explicit list |
| Path traversal or key injection through run ids and project ids | Strict regex on both; S3 keys are built only from validated parts |
| Oversized or malformed uploads | Presigned URLs per digest; the indexer validates shape and skips bad bundles; detail responses are capped |
| Playground abuse runs up the Bedrock bill | No user code; size limits; per-visitor and daily quotas; per-route throttling; replay is free; bisect is weighted |
| Prompt injection through playground questions | The agent's tools are simulated and read-only, and the only side effect (SMS) is a print in Lambda that is never sent; the injection risk is limited to the text of the answer, which the checks judge |
| A replay quietly calls the real model or repeats side effects | Hash and position matching with a hard stop on divergence; effect tools are simulated after a fork |
| A recorded "fix" is fabricated | Runs are content-addressed; a fork records which step changed and how; any reader can re-check the verdicts with the checks file |
| Public S3 exposure | The bucket blocks all public access, uses SSE, and enforces bucket-owner ownership; 180-day lifecycle on bundles |

Known gaps: no per-user authentication (one key per stack); quotas key on the source IP, which a determined abuser can rotate (the global daily cap is the backstop); bundles are not signed.

## 6. Limits and next steps

- Concurrent tool execution and streaming partial output are not recorded.
- Tools that read the clock or randomness inside themselves replay correctly (their results are recorded), but a live fork sees today's values.
- Next:
  - signed bundles;
  - per-user auth with Cognito;
  - an OpenTelemetry exporter so runs appear next to existing traces;
  - automatic `export-test` for every fixed bisect.
