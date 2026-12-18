# Agent Time Machine

[![CI](https://github.com/SantoshMalana/AGENT-TIME-MACHINE/actions/workflows/ci.yml/badge.svg)](https://github.com/SantoshMalana/AGENT-TIME-MACHINE/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/SantoshMalana/AGENT-TIME-MACHINE)

**Monitoring tells you something went wrong. Agent Time Machine lets you go back, fix it, and prove it.**

A time-travel debugger for AI agents built with [Strands Agents](https://strandsagents.com) on Amazon Bedrock.
It records every step an agent takes, so you can **replay** a failure exactly, **rewind** to the broken step,
**change one thing**, **compare** the two runs, and **prove** the fix with plain Python checks.

* **Live dashboard:** https://main.d2oumwbp2wd58q.amplifyapp.com
* **Try it yourself (runs the real agent on AWS):** https://main.d2oumwbp2wd58q.amplifyapp.com/#/playground
* **Public API:** https://gp4jeuk1qc.execute-api.us-east-1.amazonaws.com/v1/projects/demo/runs
* **Design notes and threat model:** [docs/DESIGN.md](docs/DESIGN.md)

*Built during WeMakeDevs Winter Hacks (Dec 17–20, 2026). Both demo agents are the organisers' own project ideas:
**#1 Fog Mode** ("deciding when to send an alert when train updates are patchy") and **#5 Blanket Run** ("when two
volunteers claim the same bundle"). Agent Time Machine is the tool that debugs them.*

## Try it in 2 minutes

**Watch the story first, no waiting.** [Play the story](https://main.d2oumwbp2wd58q.amplifyapp.com/#/run/run_20261217-162827_167e78?tour=1)
walks through seven real Amazon Bedrock (Nova) runs with captions: the failure, the exact replay, the fork that fixes
it, the root cause against a control group, side effects that never repeat, the agent's words vs its actions, and the
fix exported as a test and a training pair.

**In the browser, nothing to install.** Open the [playground](https://main.d2oumwbp2wd58q.amplifyapp.com/#/playground)
and ask the Fog Mode agent a question. It runs for real on AWS Lambda and Amazon Bedrock. Then, on the run page:

1. **Replay exactly**: the diff shows the replay is identical, with 0 model calls.
2. **Fork here** on step 2: click *Use the real status*, and the checks turn from FAIL to PASS.
3. **Find root cause**: Agent Time Machine re-fetches each tool step on its own, compares it with a control group
   that reruns the same data, and names step 2 (*4/4 vs 0/4, p = 0.014*). Live progress shows while it runs.
4. **Export** the fix as a pytest regression test (the recording is embedded; it replays in CI with no credentials)
   or, for a prompt fix, as a training pair in Amazon Nova's DPO format.

**On your machine, no AWS account needed.** The whole story runs offline in a few seconds:

```bash
pip install "git+https://github.com/SantoshMalana/AGENT-TIME-MACHINE"
atm demo
```

`atm demo` uses a built-in offline model that makes the same mistake as the real one. Add `--live` to run it on
Amazon Bedrock instead. Or open the repo in **GitHub Codespaces** (badge above), where everything is installed for you.

**Share what you find.** Every run and comparison has its own link: `.../#/run/<runId>` and `.../#/diff/<a>/<b>`.

---

## The winter story

It's a foggy December night in Delhi. **Rahul** is going home for the holidays on two trains. He asks *Fog Mode*,
a travel agent, whether he'll make his connection at New Delhi.

The train-status feed has gone quiet in the fog. It returns an empty status from 15:30, with the delay defaulted
to **0**. The agent trusts it and tells Rahul: **"You will make your connection comfortably."** The real train is
95 minutes late. Rahul misses his train home.

The developer can't reproduce it: models never answer the same way twice, and re-running the bot could send Rahul
another SMS. With Agent Time Machine:

| Step | What happens |
| --- | --- |
| **Record** | The run is saved step by step: 6 steps, every model call and tool call. |
| **Replay** ×3 | Identical every time. **0** calls to Bedrock, **0** side effects re-run. |
| **Check** | Plain Python rule: *never promise a connection on stale data* → **FAIL**. |
| **Fork @ step 2** | Same run, but the status tool returns the truth (95 min late) → the agent now says *"you will NOT make it, take 12394 at 22:40"* → **PASS**. |
| **Fork @ step 6** | Keep the bad data, add a rule to the prompt → the agent warns Rahul… but **invents train 12928**. The check catches it → **FAIL**. |
| **Fork again** | Tighter rule → the agent calls `find_next_train` and recommends the real 12394 → **PASS**. |
| **Diff** | Shows exactly where the runs split: step 2 for the data fix, step 6 for the prompt fix. |

Root cause found, two fixes tried, a second bug caught, final fix proven, all from real data with no AI judge.

### A second story: Blanket Run (side effects)

On the coldest night of the year, *Blanket Run* dispatches trucks of blankets to Delhi's night shelters. The
dispatch-log service times out and the adapter quietly serves the noon cache, so the agent sends Kashmere Gate a
**second truck**. On real Nova it went further: it dispatched 150 blankets from a warehouse that had 100. Debugging
it by re-running the agent would send real trucks again. In our live run with Amazon SNS, the recording sent
**3 real "TRUCK DISPATCHED" emails**; three replays sent **0**, the fork with the real log sent **0** (simulated) and
passed, and bisect confirmed the dispatch log (step 4) as the root cause: 3/3 vs 0/3 with the same data, p = 0.05.

```bash
atm demo --story blanket
```

## Why this matters

Agents are moving into real products, and their failures cost real money and trust. Today's tools (tracing,
monitoring, evals) **show** you what an agent did. Very few let you **re-run** it safely and **prove** a fix:

* **Not reproducible:** temperature 0 is not deterministic, and tools and websites change.
* **Not safe to re-run:** refunds, emails and file deletes would happen again.
* **Root cause is unsolved:** on the [Who&When benchmark](https://arxiv.org/abs/2505.00212) (ICML 2025), the best
  automatic method names the failing agent 53.5% of the time but the failing **step** only **14.2%** of the time.
  Agent Time Machine finds the step by *experiment*: change only that step, re-run, compare with a control group, and
  see if the check flips from FAIL to PASS.

## How it works

```mermaid
flowchart LR
  subgraph Laptop["Developer laptop"]
    CLI["atm CLI<br/>record · replay · fork · diff · check<br/>bisect · export-test · export-pairs · push"]
    AG["Your Strands agent<br/>+ TimeMachine middleware"]
    ST[(".atm/ run store<br/>runs + content blobs")]
    CLI -->|sets mode, runs it| AG
    AG -->|writes scrubbed steps| ST
  end
  subgraph AWS["AWS · us-east-1"]
    BR["Amazon Bedrock<br/>(Nova)"]
    API["API Gateway HTTP API<br/>+ api Lambda"]
    S3[("S3<br/>bundles + blobs")]
    IDX["indexer Lambda"]
    DDB[("DynamoDB<br/>runs + steps")]
    AMP["Amplify<br/>dashboard"]
    RUN["playground runner Lambda<br/>(Strands layer)"]
    SNS["Amazon SNS<br/>real alerts"]
  end
  AG <-->|model calls| BR
  AG -->|side effects, record only| SNS
  CLI -->|push: presigned URLs| API
  ST -->|direct upload| S3
  S3 -->|S3 event| IDX --> DDB
  AMP --> API --> DDB
  API --> S3
  AMP -->|ask · replay · fork · bisect| RUN
  RUN <-->|model calls| BR
  RUN --> S3
```

**Two lines in your agent:**

```python
from atm import TimeMachine
TimeMachine.attach(agent, read_only=["get_train_status", "get_transfer_time", "find_next_train"])
```

Tools not listed as read-only are treated as **side effects**: never re-run during replay, and simulated in forks.

### Under the hood

* **Capture with Strands middleware.** `InvokeModelStage` and `ExecuteToolStage` wrap every model call and tool
  call. A wrap handler can pass the call through (record), or skip it and return a saved result (replay). One
  plugin, no network proxy.
* **Exact replay.** Model calls are matched by **position + request hash**. Tool calls are matched by
  **toolUseId**. The hash covers role and content, system prompt, tool specs and model settings, and ignores
  Strands' volatile `tracking_id` and `metadata`. If the code or prompt changed, replay stops with
  *"diverged at step N"* instead of serving a wrong answer.
* **Fork by re-execution.** Steps 1..N−1 come from the recording (instant, free), step N gets the change (a new tool
  result or a new system prompt), and the rest runs live against Bedrock.
* **Diff by decision.** Steps are aligned like `git diff` (`difflib`) on what each model call *decided* (which tool,
  or answer), then compared by payload. The first divergence is highlighted.
* **Automatic root cause (`atm bisect`), with a control group.** For a failing run, change one tool result at a
  time, re-run the agent live and re-check. A pass on its own proves little, because live model calls vary: maybe a
  plain rerun would have passed too. So every step that flips is also rerun the same number of times with its
  **original** data (a placebo), and the two groups are compared with **Fisher's exact test**. A step is *confirmed*
  only when the change beats the control (the default 4/4 vs 0/4 gives p = 0.014; 3/3 vs 0/3 is exactly 0.05). If the same
  data passes just as often, the failure is reported as **flaky**: model randomness, not one step's data.
  * `--strategy refresh` (default) re-fetches that one tool live with the same arguments: *what if it had returned
    today's data?* In causal terms this is a **surgical intervention**: it changes only that value, to its true value.
    Steps whose fresh data is identical are skipped before any model call.
  * `--strategy remove` replaces the result with "data unavailable". That is a **fat-handed intervention**: it also
    tells the model that data is missing, and on real Nova the agent turned cautious at *every* step, so every step
    "flipped". Bisect therefore names a cause only when the effect is **specific** to one step, and otherwise reports
    *inconclusive* instead of guessing.
* **Regression tests from recordings (`atm export-test`).** Turn a run, usually the fork that fixed the bug, into
  a pytest file plus a small fixture. In CI it replays against today's code with **no model calls and no
  credentials** and re-runs the checks. It fails if behaviour changes (*"diverged at step N"*) or the bug comes back.
  [`tests/regression/`](tests/regression) holds two such tests made from **real Bedrock (Nova) runs**.
* **Real side effects, provably not repeated.** With `ATM_ALERT_TOPIC_ARN` set to the stack's **Amazon SNS** topic,
  Fog Mode's SMS alert and Blanket Run's truck dispatch really publish (subscribe your email to watch). `atm demo`
  counts them: the recording sends 1, three replays send 0, the fork sends 0. The public playground never gets the
  topic, so visitors cannot message anyone.
* **Every fix becomes training data (`atm export-pairs`).** A prompt fork that turns a failing run into a passing one
  holds a verified preference: the same situation, a bad decision (the original) and a good one (the fork). Export
  them as JSONL, generic or in Amazon Nova's DPO format (`bedrock-conversation-2024` with preferred and
  non-preferred candidates) for fine-tuning on SageMaker AI. Data forks are skipped on purpose: the model saw
  different data, so a better answer there is a better outcome, not a better decision.
* **Real checks, not AI judges.** `examples/fog_mode/checks.py` recomputes the facts from the recorded tool
  results: is the status fresh? Does arrival plus the platform walk beat the departure? Did every train number come
  from a tool?
* **Secrets never leave the laptop.** Emails, phones, cards (Luhn-checked), Aadhaar, PAN and API keys become stable
  placeholders (`<email_1>`) *before* hashing and storing, so replay still matches exactly.
* **Git-like storage.** Payloads are content-addressed by SHA-256, so forks and replays reuse their parent's data.
  Pushing 3 replays uploaded 0 new payloads. `atm stats` shows the numbers: in `atm demo`, 244 payload references
  are stored as 97 files (48% less storage). On the dashboard's real Nova runs, replays and the recorded part of
  forks saved over 110,000 Bedrock tokens.
* **Tools run one at a time** (`SequentialToolExecutor`), because Strands runs them in parallel by default and that
  scrambles step order.

**What "exact" means:** replay is deterministic within the recorded boundary, which is every model call and every
tool call. It does not snapshot the Python process, files or outside services. Each run stores an environment
fingerprint (code hash, lockfile hash, Python and Strands versions) for that reason.

## Quick start

```bash
pip install -e ".[dev]"
pytest                                             # 104 tests, offline, no AWS needed
atm demo                                           # the whole story offline; --live uses Bedrock

atm record -- python examples/fog_mode/bot.py      # needs AWS credentials with Bedrock (Nova) access
atm replay last --times 3                          # exact replay: 0 model calls
atm fork <run> --at 2 --tool-result examples/fog_mode/fixes/real_status_12056.json
atm fork <run> --at 6 --system-prompt examples/fog_mode/fixes/stale_data_rule.txt
atm diff <run-a> <run-b>
atm check <run> [<run> ...] --checks examples/fog_mode/checks.py
FOG_FEED=recovered atm bisect <run> --checks examples/fog_mode/checks.py --all   # root cause, 4 tries + 4 controls
atm export-test <fork> --checks examples/fog_mode/checks.py --agent atm.demo.fog:build_agent  # CI test
atm export-pairs --format nova --out pairs.jsonl   # forks that fixed a failure -> DPO preference pairs
atm stats                                          # tokens and storage saved
atm pull --project playground                      # download public runs (no key) and replay them locally
atm check --all --agent fog-mode --checks examples/fog_mode/checks.py   # re-check every run after a rule change
```

### Cloud (optional)

```bash
atm cloud keygen                                   # prints a key (secret) and its SHA-256 hash
python infra/build_layer.py                        # Strands layer for the playground (Linux arm64 wheels)
sam build -t infra/template.yaml && sam deploy --guided   # ApiKeyHash = the hash
atm cloud login --api <ApiUrl> --key <key> --project demo
atm push --all
./dashboard/deploy.sh                              # or .\dashboard\deploy.ps1 on Windows

# optional: make the demo agents' alerts real (Amazon SNS)
aws sns subscribe --topic-arn <AlertTopicArn> --protocol email --notification-endpoint <your email>
export ATM_ALERT_TOPIC_ARN=<AlertTopicArn>        # PowerShell: $env:ATM_ALERT_TOPIC_ARN="<AlertTopicArn>"
```

The `demo` and `playground` projects are public and read-only, so the dashboard ships no key. Every write needs
the API key, and AWS only stores its hash. `infra/build_layer.py` installs the playground's Strands layer from a
Linux-resolved lock file, so it builds the same on Windows, macOS and Linux (SAM's own pip builder pulls in
Windows-only packages when run on Windows).

The playground is guarded because it calls a paid model: it only runs the built-in demo agent, limits input sizes,
and enforces a per-visitor and a daily quota in DynamoDB, with API Gateway throttling on top. See
[docs/DESIGN.md](docs/DESIGN.md#312-the-public-playground).

## AWS services used

| Service | Role |
| --- | --- |
| **Strands Agents** (AWS open source) | The agent framework; its middleware powers record, replay and fork |
| **Amazon Bedrock** (Nova 2 Lite) | The demo agent's model |
| **Amazon SNS** | Real alerts from the demo agents (SMS-style alert, truck dispatch), to prove replays and forks never repeat a side effect |
| **AWS Lambda** ×3 | `api`: presigned push, runs, run detail, diff. `indexer`: S3 event to DynamoDB (idempotent). `play-runner`: runs the agent for the playground, with an async self-invoke for bisect and Strands in a Lambda layer |
| **API Gateway** (HTTP API) | Public read API, authenticated push and the playground routes, throttled per route |
| **Amazon S3** | Private, encrypted store of run bundles and content-addressed payloads |
| **Amazon DynamoDB** | Single-table index: runs per project and steps per run, a GSI for run lookup, and playground quota counters that expire by TTL |
| **AWS Amplify Hosting** | The dashboard |
| **Cloudscape** (AWS open source) | The dashboard's design system, the same one the AWS Console uses |
| **AWS SAM** | Infrastructure as code (`infra/template.yaml`) |

## What we found on real Nova runs

These came out of using the tool on Amazon Nova 2 Lite, not from the offline demo model:

1. **Removing data makes every step look guilty.** Replacing any single tool result with "data unavailable" made
   the agent cautious, so all three steps "fixed" the failure. That is why bisect re-fetches data (a surgical change)
   by default, and reports removal as inconclusive unless the effect is specific to one step.
2. **A plausible prompt fix can invent facts.** The first Fog Mode prompt fix stopped the false promise but made up
   train 12928. The *no invented trains* check failed it; a tighter rule passed and became a training pair.
3. **The agent's words and its actions can disagree.** Given a rule not to dispatch on a stale log, Nova once wrote
   "the dispatch log was stale, so I proceeded to send blankets" and claimed it "stayed within warehouse stock" after
   sending 150 of 100. In another fork it wrote "I've **staged** the deliveries… please advise", while the timeline
   shows it had already called `dispatch_blankets` three times. In production, three trucks would have left. Only
   the step-by-step record shows this, and the checks fail it whatever the answer says.
4. **Promises without actions, and invented inputs.** Across 18 real Fog Mode runs (originals and forks), 4 told the
   traveller "I'll send you an SMS with this advice right now" and never called `send_alert`, and 3 asked for the
   platform walk between platforms 4 and 10, which neither the traveller nor any tool mentioned (the trains use 2 and
   16). Both are caught by deterministic checks (*sms promise kept*, *right platforms*), not by reading the answer.
5. **The control group matters, and on these bugs the data was the cause.** Both stories' root causes held up
   against same-data reruns: 3/3 vs 0/3, p = 0.05.

## Related work, and what is different here

Parts of this exist. As far as we know, no single tool combines all of them.

| Tool or paper | What it does | What Agent Time Machine adds |
| --- | --- | --- |
| [LangGraph time travel](https://docs.langchain.com/oss/python/langgraph/use-time-travel) | Resume or fork a graph from a saved checkpoint; replayed nodes **re-execute** live | Exact replay with zero model calls and a hard stop on divergence; side effects simulated |
| [Laminar debugger](https://laminar.sh/docs/debugger/introduction) | Rerun against a recorded trace with earlier LLM calls served from cache; a coding agent can drive the loop | Deterministic checks, side-effect classes, automatic root cause with a control group, Strands and Bedrock built in |
| Trace viewers (Langfuse, LangSmith, Arize) | Show traces; re-run a single model call in a playground | Re-run the whole agent from any step |
| [Chronicle](https://arxiv.org/abs/2609.20625) (2026) | Cut-point replay: serve some recorded boundaries, run the rest live, as regression tests in CI | The same idea powers `atm export-test`; we add forks, diffs and bisect |
| [ReplayRCA](https://arxiv.org/abs/2610.41025) (2026) | Benchmark that scores failure diagnoses by intervention, against a placebo replay | Our bisect uses the same placebo idea, as a developer tool rather than a benchmark |
| [AgenTracer](https://arxiv.org/abs/2509.03312) (ICLR 2026) | Counterfactual replay and fault injection to label failures, then a trained model that predicts the failing step | We run the experiment on your own failure instead of predicting it |

## Project layout

```
src/atm/            core: timemachine.py (middleware), hashing, store, diff, checks, scrub, bisect, metrics,
                    session (in-process runs), testing (export-test), pairs (export-pairs), cli, cloud
src/atm/demo/       Fog Mode and Blanket Run agents, their checks, offline policy models, SNS notifications
src/atm/aws/        Lambda handlers: api.py, indexer.py, runner.py (playground)
infra/              SAM stack and the Strands layer requirements
dashboard/          React + Vite + TypeScript + Cloudscape dashboard and playground
examples/           fog_mode/ and blanket_run/: agent scripts, their fixes and their checks
tests/              104 tests: scripted and offline models, real CLI subprocesses, mocked AWS (moto)
tests/regression/   regression tests exported from real Bedrock runs (replay with no credentials)
docs/DESIGN.md      decisions, the bisect lesson, threat model
```

## Honest limits and what's next

* Strands (Python) agents only for now. Next: an OpenAI/LangGraph adapter and an HTTP-level recorder.
* Replay covers model and tool calls, not files or browser state. Next: link each step to a file snapshot.
* Tools must run one at a time, and streaming output is recorded only as the final message.
* Bisect re-fetches or removes tool results and needs a few live reruns per suspect step (4 tries + 4 controls by default).
  Next: sequential testing to stop early, joint causes (delta debugging), and bisecting across prompt and model
  versions.
* The `nova` pair format writes tool calls as text; check it against the current Nova DPO documentation before
  training, and expect to need on the order of a thousand pairs.
* The cloud has one API key per stack. Next: per-user sign-in with Amazon Cognito and signed bundles.

## AI tools used

Claude (Anthropic) was used as a pair programmer for design review, code and tests. I made the final design
decisions, ran every test against real Bedrock on my own AWS account, and every run shown in the dashboard is real.

## License

Apache-2.0
