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

*Built during WeMakeDevs Winter Hacks (Dec 17–20, 2026).*

## Try it in 2 minutes

**In the browser, nothing to install.** Open the [playground](https://main.d2oumwbp2wd58q.amplifyapp.com/#/playground)
and ask the Fog Mode agent a question. It runs for real on AWS Lambda and Amazon Bedrock. Then, on the run page:

1. **Replay exactly**: the diff shows the replay is identical, with 0 model calls.
2. **Fork here** on step 2: click *Use the real status*, and the checks turn from FAIL to PASS.
3. **Find root cause**: Agent Time Machine re-fetches each tool step on its own and names step 2.

**On your machine, no AWS account needed.** The whole story runs offline in about 10 seconds:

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
**second truck** and Nizamuddin shelter gets nothing. Debugging it by re-running the agent would send real trucks
again. With Agent Time Machine, replays send **0 trucks**, forks **simulate** every dispatch, the fork with the real
log passes, and bisect names the dispatch log (step 4) as the root cause.

```bash
atm demo --story blanket
```

## Why this matters

Agents are moving into real products, and their failures cost real money and trust. Today's tools (tracing,
monitoring, evals) **show** you what an agent did. Very few let you **re-run** it safely and **prove** a fix:

* **Not reproducible:** temperature 0 is not deterministic, and tools and websites change.
* **Not safe to re-run:** refunds, emails and file deletes would happen again.
* **Root cause is unsolved:** on the [Who&When benchmark](https://arxiv.org/abs/2505.00212), the best automatic
  method finds the step that caused a failure only about 14% of the time. Agent Time Machine finds it by
  *experiment*: fork the step, re-run, and see if the check flips from FAIL to PASS.

## How it works

```mermaid
flowchart LR
  subgraph Laptop["Developer laptop"]
    CLI["atm CLI<br/>record · replay · fork · diff · check<br/>bisect · export-test · push"]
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
  end
  AG <-->|model calls| BR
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
* **Automatic root cause (`atm bisect`).** For a failing run, change one tool result at a time, re-run the agent live
  and re-check. The earliest step whose change turns FAIL into PASS is the root cause, marked *confirmed* when every
  try flips (`--repeats 3`).
  * `--strategy refresh` (default) re-fetches that one tool live with the same arguments: *what if it had returned
    today's data?* Steps whose fresh data is identical are skipped before any model call. For Fog Mode, once the feed
    recovers (`FOG_FEED=recovered`), only step 2's data changes, and it alone flips the verdict.
  * `--strategy remove` replaces the result with "data unavailable". We found on real Nova that the agent turns
    cautious whenever *any* data is missing, so every step "flips". Bisect therefore only names a cause when the
    effect is **specific** to one step, and otherwise reports *inconclusive* instead of guessing.
* **Regression tests from recordings (`atm export-test`).** Turn a run, usually the fork that fixed the bug, into
  a pytest file plus a small fixture. In CI it replays against today's code with **no model calls and no
  credentials** and re-runs the checks. It fails if behaviour changes (*"diverged at step N"*) or the bug comes back.
  [`tests/regression/`](tests/regression) holds two such tests made from **real Bedrock (Nova) runs**.
* **Real checks, not AI judges.** `examples/fog_mode/checks.py` recomputes the facts from the recorded tool
  results: is the status fresh? Does arrival plus the platform walk beat the departure? Did every train number come
  from a tool?
* **Secrets never leave the laptop.** Emails, phones, cards (Luhn-checked), Aadhaar, PAN and API keys become stable
  placeholders (`<email_1>`) *before* hashing and storing, so replay still matches exactly.
* **Git-like storage.** Payloads are content-addressed by SHA-256, so forks and replays reuse their parent's data.
  Pushing 3 replays uploaded 0 new payloads. `atm stats` shows the numbers: in `atm demo`, 160 payload references
  are stored as 60 files, and the replays served 19,380 tokens from recordings instead of Bedrock.
* **Tools run one at a time** (`SequentialToolExecutor`), because Strands runs them in parallel by default and that
  scrambles step order.

**What "exact" means:** replay is deterministic within the recorded boundary, which is every model call and every
tool call. It does not snapshot the Python process, files or outside services. Each run stores an environment
fingerprint (code hash, lockfile hash, Python and Strands versions) for that reason.

## Quick start

```bash
pip install -e ".[dev]"
pytest                                             # 83 tests, offline, no AWS needed
atm demo                                           # the whole story offline; --live uses Bedrock

atm record -- python examples/fog_mode/bot.py      # needs AWS credentials with Bedrock (Nova) access
atm replay last --times 3                          # exact replay: 0 model calls
atm fork <run> --at 2 --tool-result examples/fog_mode/fixes/real_status_12056.json
atm fork <run> --at 6 --system-prompt examples/fog_mode/fixes/stale_data_rule.txt
atm diff <run-a> <run-b>
atm check <run> [<run> ...] --checks examples/fog_mode/checks.py
FOG_FEED=recovered atm bisect <run> --checks examples/fog_mode/checks.py --repeats 3 --all   # root cause
atm export-test <fork> --checks examples/fog_mode/checks.py --agent atm.demo.fog:build_agent  # CI test
atm stats                                          # tokens and storage saved
```

### Cloud (optional)

```bash
atm cloud keygen                                   # prints a key (secret) and its SHA-256 hash
python infra/build_layer.py                        # Strands layer for the playground (Linux arm64 wheels)
sam build -t infra/template.yaml && sam deploy --guided   # ApiKeyHash = the hash
atm cloud login --api <ApiUrl> --key <key> --project demo
atm push --all
./dashboard/deploy.sh                              # or .\dashboard\deploy.ps1 on Windows
```

The `demo` and `playground` projects are public and read-only, so the dashboard ships no key. Every write needs
the API key, and AWS only stores its hash. `infra/build_layer.py` installs the playground's Strands layer from a
Linux-resolved lock file, so it builds the same on Windows, macOS and Linux (SAM's own pip builder pulls in
Windows-only packages when run on Windows).

The playground is guarded because it calls a paid model: it only runs the built-in demo agent, limits input sizes,
and enforces a per-visitor and a daily quota in DynamoDB, with API Gateway throttling on top. See
[docs/DESIGN.md](docs/DESIGN.md#311-the-public-playground).

## AWS services used

| Service | Role |
| --- | --- |
| **Strands Agents** (AWS open source) | The agent framework; its middleware powers record, replay and fork |
| **Amazon Bedrock** (Nova 2 Lite) | The demo agent's model |
| **AWS Lambda** ×3 | `api`: presigned push, runs, run detail, diff. `indexer`: S3 event to DynamoDB (idempotent). `play-runner`: runs the agent for the playground, with an async self-invoke for bisect and Strands in a Lambda layer |
| **API Gateway** (HTTP API) | Public read API, authenticated push and the playground routes, throttled per route |
| **Amazon S3** | Private, encrypted store of run bundles and content-addressed payloads |
| **Amazon DynamoDB** | Single-table index: runs per project and steps per run, a GSI for run lookup, and playground quota counters that expire by TTL |
| **AWS Amplify Hosting** | The dashboard |
| **Cloudscape** (AWS open source) | The dashboard's design system, the same one the AWS Console uses |
| **AWS SAM** | Infrastructure as code (`infra/template.yaml`) |

## Project layout

```
src/atm/            core: timemachine.py (middleware), hashing, store, diff, checks, scrub, bisect, metrics,
                    session (in-process runs), testing (export-test), cli, cloud
src/atm/demo/       the Fog Mode agent, its checks, and an offline policy model for `atm demo` and CI
src/atm/aws/        Lambda handlers: api.py, indexer.py, runner.py (playground)
infra/              SAM stack and the Strands layer requirements
dashboard/          React + Vite + TypeScript + Cloudscape dashboard and playground
examples/fog_mode/  the demo agent script, its fixes and its checks
tests/              83 tests: scripted and offline models, real CLI subprocesses, mocked AWS (moto)
tests/regression/   regression tests exported from real Bedrock runs (replay with no credentials)
docs/DESIGN.md      decisions, the bisect lesson, threat model
```

## Honest limits and what's next

* Strands (Python) agents only for now. Next: an OpenAI/LangGraph adapter and an HTTP-level recorder.
* Replay covers model and tool calls, not files or browser state. Next: link each step to a file snapshot.
* Tools must run one at a time, and streaming output is recorded only as the final message.
* Bisect re-fetches or removes tool results; next it will also try prompt and model changes per step, and run
  trials in parallel.
* The cloud has one API key per stack. Next: per-user sign-in with Amazon Cognito and signed bundles.

## AI tools used

Claude (Anthropic) was used as a pair programmer for design review, code and tests. I made the final design
decisions, ran every test against real Bedrock on my own AWS account, and every run shown in the dashboard is real.

## License

Apache-2.0
