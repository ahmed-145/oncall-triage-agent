# oncall-triage-agent

[![CI](https://github.com/ahmed-145/oncall-triage-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/ahmed-145/oncall-triage-agent/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](https://github.com/ahmed-145/oncall-triage-agent/blob/main/LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB)](https://docs.python.org/3.12/)
[![Live demo](https://img.shields.io/badge/live%20demo-Vercel-black)](https://oncall-triage-agent.vercel.app)
[![Coverage floor 60%](https://img.shields.io/badge/coverage%20floor-60%25-blue)](https://github.com/ahmed-145/oncall-triage-agent/actions/workflows/ci.yml)

At 3 a.m., an on-call engineer gets paged for a failing Kubernetes service.
Before they can name a cause, they have to piece together metrics from Prometheus, logs from Loki, and cluster state from Kubernetes.

In this Kubernetes demo, Alertmanager sends an alert to a FastAPI service. The agent gathers evidence with five fixed, read-only tools. It ranks the supported hypotheses from eight known causes, gives each a confidence score, and writes a Markdown incident report. If the evidence supports an action, the workflow pauses for human approval. Approval releases one command from a fixed catalogue and its rollback in the report. The engineer decides whether to run it. The agent never does.

## Try it in 60 seconds

Replay three incidents against the hosted rules engine:

```bash
curl -s https://oncall-triage-agent.vercel.app/demo/container-memory
curl -s https://oncall-triage-agent.vercel.app/demo/queue-unavailable
curl -s https://oncall-triage-agent.vercel.app/demo/pool-timeouts
```

Or, from the repo root with the Python dependencies installed, replay the authored fixtures locally. This needs no cluster, Docker, or model:

```bash
python3 -m triage.evaluate --mode rules --measure
```

**Rules are the default.** In the paired CPU benchmark, the 7B model's cold
request hit the client's **15-second timeout**. On eight captured alerts,
warm 7B hybrid replay took **7.62 s p95**, versus **0.36 ms** for rules,
with the same top-1 result. The 0.5B hybrid also matched rules and added a
median of about **600 ms**. These are warm offline timings. Production
tail latency remains unmeasured. [Benchmark and limits](#paired-05b-and-7b-comparison)

```mermaid
flowchart LR
  Traffic --> Shop
  Shop --> Postgres
  Shop --> Redis
  Redis --> Worker
  Shop --> Prometheus
  Kubernetes --> Prometheus
  Kubernetes --> Alloy --> Loki
  Prometheus --> Alertmanager --> Agent
  Agent --> Tools
  Tools --> Prometheus
  Tools --> Loki
  Tools --> Kubernetes
  Agent --> Rules --> Model["Optional Ollama ranking"] --> Report["Markdown report for human review"]
```

[Two-minute walkthrough](https://github.com/ahmed-145/oncall-triage-agent/releases/download/demo-v1/oncall-demo.mp4)

**Live demo:** https://oncall-triage-agent.vercel.app serves three replay cases on a free Vercel deployment, no cluster needed. See [DEMO.md](DEMO.md).

## Run the demo

Install Docker, kind, kubectl, Make, and Python 3.12. From the repo root, run:

```bash
make demo
kubectl --context kind-oncall -n oncall rollout status deployment/shop
kubectl --context kind-oncall -n oncall rollout status deployment/prometheus
kubectl --context kind-oncall -n oncall rollout status deployment/triage
./faultctl inject oom
make reports
kubectl --context kind-oncall -n oncall exec deployment/triage -- cat /reports/REPORT_ID.md
./faultctl clear
```

The traffic generator submits orders in the background. Give the telemetry stack time to start before injecting a fault. The eight fault IDs are `bad-deploy`, `slow-query`, `db-leak`, `oom`, `crash-loop`, `redis-down`, `dependency-timeout`, and `cpu-throttle`. The fault CLI targets the `kind-oncall` context and `oncall` namespace.

For the provisioned Grafana dashboard, run `kubectl --context kind-oncall -n oncall port-forward svc/grafana 3000:3000`. Open localhost:3000, sign in with the demo Grafana defaults, and select **On-call demo**. Open Explore and choose Loki to inspect the `{app="shop"}` stream.

## Develop

Install the runtime and development dependencies together:

```bash
python3 -m pip install -r requirements-dev.txt
make check
```

The webhook suite skips locally only when the environment denies socket-pair
I/O required by Starlette’s `TestClient`. GitHub Actions fails if it encounters
that restriction. CI on `dbb1668` passed all 45 tests.
[CI run](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/48162289745).

Set `WEBHOOK_TOKEN` before starting the FastAPI service outside the provided
demo deployment. Startup fails if the token is missing or blank.

**Repo layout.** `triage/` contains the agent and evaluators, `shop/` the demo application, `ops/` the Kubernetes manifests, `fixtures/` the replay inputs, and `tests/` the test suite. `faultctl` injects and clears demo faults.

## What the tests cover

`make check` runs Ruff, mypy, and the 45-test pytest suite. Three tests in `tests/test_engine.py` exercise the boundary between incident evidence, model output, and the report:

| Test | What it verifies |
|---|---|
| `test_untrusted_text_never_reaches_model_prompt` | Inspects the outgoing model request and checks that instruction-like text from a Loki log is absent. |
| `test_hostile_alert_label_round_trips_through_report_footer` | Writes a hostile alert label into a report and reads it back, checking that the footer remains parseable and preserves the label. |
| `test_model_outage_preserves_deterministic_result` | Forces a model timeout in hybrid mode and checks that the rules-based OOM ranking survives, the report marks the model unavailable, and the action still awaits approval. |

## Results at a glance

| Result | How measured |
|---|---|
| 8/10 top-1 and 9/10 top-3 | `make replay` compares the ranking with the expected cause on each of the ten authored fixtures. The rules engine placed it first in eight cases and in the first three in nine. |
| 112 evidence records, `oom` ranked first at 0.897235 | Replay the [committed OOM capture](fixtures/captured/oom.json) with `python3 -m triage.evaluate --mode rules --fixtures fixtures/captured/oom.json --measure`. The replay reproduces the live ranking from those records. |
| 1.743 s alert-to-report | The [live kind run](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/47975133444) that produced the OOM capture measured elapsed time from the alert timestamp to the report. |
| 0.05 ms rules p50 | The [paired benchmark](#paired-05b-and-7b-comparison) timed offline investigation on each authored fixture with the model disabled and reported the median. |

![OOM incident report excerpt showing the ShopRestarting alert, a 90% memory-limit diagnosis and a command withheld pending human approval](docs/incident-report.png)

## Evaluate

```bash
make replay REPLAY_ARGS=--measure
make eval EVAL_ARGS='--fault oom'
make eval
```

Replay uses ten authored fixtures, including one case with stale signals and one with missing evidence. The live harness injects eight faults and reads the first matching new report per fault. It measures injection-to-observation and alert-to-report time separately. It waits for telemetry to settle between faults and clears injected configuration when the run exits.

**Historical replay benchmark** using the original constant rules score, ten fixtures, Ollama and `qwen2.5:0.5b` on a GitHub Actions CPU runner. Confident-and-wrong counts wrong top-ranked causes scoring at least 0.8. These confidence scores are heuristics.

| Mode | Top 1 | Top 3 | Confident and wrong | Mean latency | Total tokens | Model used |
|---|---:|---:|---:|---:|---:|---:|
| Rules | 80% | 90% | 10% | 0.07 ms | 0 | 0/10 |
| Model | 20% | 40% | 0% | 911.07 ms | 1,605 | 10/10 |
| Hybrid | 80% | 90% | 10% | 772.67 ms | 1,691 | 10/10 |

**Current local replay** uses the evidence-weighted scorer on the same ten
authored fixtures, with Ollama unavailable.

| Mode | Top 1 | Top 3 | Confident and wrong | Top-1 coverage | Command recommendation coverage | Brier on covered cases |
|---|---:|---:|---:|---:|---:|---:|
| Rules | 8/10 | 9/10 | 0/10 | 8/10 | 8/10 | 0.0100 |
| Model unavailable | 0/10 | 0/10 | 0/10 | 0/10 | 0/10 | — |
| Hybrid rules fallback | 8/10 | 9/10 | 0/10 | 8/10 | 8/10 | 0.0100 |

Rules and hybrid fallback each placed all eight covered predictions in the
`[0.8, 1.0]` bin, with mean confidence 0.90 and observed top-1 accuracy 100%.
The other bins were empty. Brier averages squared error over issued top-1
predictions. Top-1 coverage shows how often the scorer issues one, and command
recommendation coverage shows how often it clears the action threshold.
Rules made eight calls at 0.90 and got all eight right. The overlap case
that the old scorer called incorrectly at 0.90 now declines to choose
between the two causes. The missing-signal case still abstains. This is
a result on ten authored fixtures.

Known rules replay failures:

- `overlapping-signals`: The original evidence supplies no relative timing.
  Deploy and Redis tie at 0.75, so the agent declines to select one cause.
  Redis still appears in the top three.
- `missing-cause`: The fixture supplied no structured cause signal, so the
  agent abstains.

The scorer starts primary signals at 0.90 and signals shared across causes
at 0.65. Known age subtracts up to 0.15, increasing linearly over the 300
seconds before the alert. Unknown age has no penalty and is marked
`recency unverified` in the report. A Prometheus query timestamp records
collection time, so it does not verify signal age. The score is the strongest source contribution plus
15% of the strongest contribution from a different source, capped at 0.98.
Equal leaders stay tied and incur a 0.15 ambiguity penalty. These weights
are heuristics. One fresh primary signal is enough to clear the 0.80
threshold. **Confident and wrong** counts unique incorrect top-1 predictions
at or above 0.80 as a fraction of all cases. The same threshold applies to
command recommendations. Lower-scoring unique predictions still count for
top-1 accuracy.

The historical kind and Ollama runs below used the original scorer. Run
`make eval EVAL_ARGS='--measure'` to measure live calibration with the current
scoring. The recorded OOM run below used the current scorer.

**Historical live kind results** from one isolated cluster per fault. Rules ranked the expected cause first in all eight cases. Top-3 was 8/8, confident-and-wrong was 0/8, and each investigation used five tools and zero model tokens. [Full evaluation logs](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/45789046156).

| Fault | Injection to observation | Alert to report |
|---|---:|---:|
| `bad-deploy` | 32.1 s | 1.03 s |
| `oom` | 24.8 s | 1.91 s |
| `cpu-throttle` | 27.6 s | 1.69 s |
| `slow-query` | 28.0 s | 2.12 s |
| `crash-loop` | 72.4 s | 2.13 s |
| `dependency-timeout` | 34.3 s | 1.03 s |
| `db-leak` | 19.8 s | 1.69 s |
| `redis-down` | 20.2 s | 1.76 s |
| **Mean** | **32.4 s** | **1.67 s** |

The first live run scored 7/8. CPU throttling produced an alert, but the evidence query's longer window missed the signal. The rerun used the same window for both queries. [Initial live evaluation logs](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/45788443733).

To compare all three modes using a local model:

```bash
ollama pull qwen2.5:0.5b
OLLAMA_URL=http://127.0.0.1:11434 OLLAMA_MODEL=qwen2.5:0.5b make replay
```

For live model evaluation, set `OLLAMA_URL` on `deployment/triage` to an Ollama endpoint reachable from the cluster, then run `make eval EVAL_ARGS='--mode hybrid'` or `--mode model`. Set `OLLAMA_MODEL` to select a different model.

### Historical live Ollama comparison

The benchmark ran each of the eight faults in its own kind cluster for each mode. Both model modes used Ollama with `qwen2.5:0.5b`. Each report used five evidence calls and incurred $0 in API charges. Reproduce the run from the **Full evaluation** workflow or run `make eval` once per mode against a cluster configured with Ollama. [Benchmark logs](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/45801257559).

| Mode | Top 1 | Top 3 | Confident and wrong | Mean injection to observation | Mean alert to report | Total tokens | Model used |
|---|---:|---:|---:|---:|---:|---:|---:|
| rules | 8/8 | 8/8 | 0/8 | 35.0 s | 1.58 s | 0 | 0/8 |
| model | 1/8 | 3/8 | 0/8 | 32.2 s | 2.90 s | 1283 | 8/8 |
| hybrid | 8/8 | 8/8 | 0/8 | 34.0 s | 3.63 s | 1356 | 8/8 |

Hybrid matched rules-only accuracy and took longer from alert to report. Model-only missed the top cause on seven of eight faults.

### Paired 0.5B and 7B comparison

The same scorer at `ba5868d` replayed ten authored fixtures and the same eight
evidence bundles captured in one kind run per fault. Each mode used those
same inputs without recollecting evidence. Both models ran locally in Ollama
0.12.11 on one standard 4-vCPU GitHub Actions runner with CPU inference.
The tables measure offline investigation time and total input plus output
tokens per row. They exclude cluster detection, downloads, and a separate
warm-up attempt. With eight or ten samples, the nearest-rank p95 is the
slowest case. [Run, per-case results, and capture artifacts](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/48137428513).

| Suite | Mode | Model | Top-1 | Top-3 | p50 (ms) | p95 (ms) | Tokens | API cost |
|---|---|---|---:|---:|---:|---:|---:|---:|
| Authored | rules | — | 8/10 | 9/10 | 0.05 | 0.11 | 0 | $0.00 |
| Authored | model | `qwen2.5:0.5b` | 2/10 | 4/10 | 549.95 | 719.03 | 1,600 | $0.00 |
| Authored | hybrid | `qwen2.5:0.5b` | 8/10 | 9/10 | 600.18 | 658.99 | 1,684 | $0.00 |
| Authored | model | `qwen2.5:7b-instruct-q4_K_M` | 8/10 | 8/10 | 3870.63 | 5390.42 | 1,581 | $0.00 |
| Authored | hybrid | `qwen2.5:7b-instruct-q4_K_M` | 8/10 | 9/10 | 4704.65 | 7193.48 | 1,668 | $0.00 |
| Captured live | rules | — | 7/8 | 8/8 | 0.30 | 0.36 | 0 | $0.00 |
| Captured live | model | `qwen2.5:0.5b` | 1/8 | 3/8 | 584.86 | 633.36 | 1,283 | $0.00 |
| Captured live | hybrid | `qwen2.5:0.5b` | 7/8 | 8/8 | 601.19 | 698.97 | 1,369 | $0.00 |
| Captured live | model | `qwen2.5:7b-instruct-q4_K_M` | 8/8 | 8/8 | 3868.28 | 5491.61 | 1,276 | $0.00 |
| Captured live | hybrid | `qwen2.5:7b-instruct-q4_K_M` | 7/8 | 8/8 | 4884.94 | 7618.07 | 1,372 | $0.00 |

The 7B model alone correctly ranked one more captured fault than rules,
`bad-deploy`. Rules tied it with `cpu-throttle` and abstained. One of eight
alerts is 12.5 percentage points, so the difference is a single observation.
Hybrid preserved that tie at both model sizes, so its top-1 score matched rules. On authored
fixtures the 7B model matched rules at top-1 and had one fewer top-3 hit.
Its separate cold warm-up reached the current 15-second client timeout.
All measured model requests after warm-up succeeded. Model-only rankings
carry the existing 0.50 confidence and do not clear the command recommendation
threshold. This run supports keeping rules as the default and testing a
separate model second opinion for ambiguous cases on a larger held-out set.

There were no paid inference API calls. Runtime overhead is visible in the
latency columns, while energy and production hosting costs were not measured.
The suites cover ten authored fixtures and one capture per fault in a
single-namespace, single-node kind deployment.

## Decisions and limits

- The [triage role](ops/rbac.yaml) permits reading pods, events, and ReplicaSets in the demo namespace. Evidence collection uses fixed PromQL, LogQL, and Kubernetes queries. The [MCP server](triage/mcp_server.py) exposes the same five tools over stdio.
- The model receives allowlisted structured signals and candidate IDs. External logs and alert labels stay in the report. Hybrid mode only reorders candidates already supported by the rules, and all proposed commands come from a fixed catalogue. The live LangGraph workflow abstains on tied, missing, or below-threshold evidence. Otherwise it writes a command-free report and pauses at an approval interrupt. Send `POST /incidents/{id}/approve` or `POST /incidents/{id}/reject` with the webhook Bearer token and JSON such as `{"approver":"on-call operator"}`. Approval releases the fixed command for manual use. Rejection writes the decision, supplied approver label, and UTC timestamp and keeps the report command-free. The shared token authorizes the request. The label is self-reported. The agent never executes a command.
- Reports and SQLite checkpoints share `REPORT_DIR`. They survive a process or container restart on the same volume. The demo pod uses an ephemeral volume, so replacing the pod or invoking a different serverless instance can lose access to the checkpoint. Run `make export-reports` to copy them to local `reports/` before replacing the pod. Credentials and the monitoring configuration are for the local demo.
- Alerts and evidence can overlap while the system recovers. Equal leading scores produce an explicit tie and withhold a command. The demo covers one namespace and one kind node.

## Design tradeoffs

- The rules map a small set of allowlisted signals to known causes. These cases
  largely test whether the agent notices the right signal. The 0.5B model can
  misrank or overlook it, and hybrid adds inference time. These results apply
  to the measured demo faults and fixtures.
- Raw logs and alert labels stay outside the prompt. The model sees structured
  signals, candidate IDs, and the rules baseline. Hybrid can only reorder
  causes already supported by the rules. Recovery commands come from a fixed
  catalogue and a human decides whether to run them.
- Alertmanager can retry notifications. A fingerprint and start time determine
  the report filename. The agent closes a temporary file before atomically
  linking it to that filename. One concurrent writer wins, and later
  deliveries reuse the completed report. Concurrent deliveries can still
  duplicate evidence collection before one report wins.
- Injection-to-observation includes detection and report polling.
  Alert-to-report starts at the alert timestamp. LangGraph checkpoints the approval interrupt. Sequential replay and graph
  preview use the same command-free report without waiting for a decision.

## Capture and replay live evidence

The repository includes [a real OOM capture](fixtures/captured/oom.json) from a
GitHub Actions kind run on 8 December 2026 at 03:01 UTC. It contains 112
evidence records. The live run and offline replay both ranked `oom` first
with a score of 0.897235. The live alert-to-report time was 1.743 s.
Reproduce the ranking without a cluster:

```bash
python3 -m triage.evaluate --mode rules --fixtures fixtures/captured/oom.json --measure
```

[Capture run and CI logs](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/47975133444).

To record and replay a complete eight-fault set in a separate directory:

```bash
make eval EVAL_ARGS='--record reports/captures'
python3 -m triage.evaluate --mode rules --fixtures reports/captures --measure
```

Recording saves the alert and ordered evidence from each report in a versioned
JSON bundle, along with its expected cause, original report path, and capture
time. It preserves the original timestamps and links. When available, the
captured alert-to-report duration is reported separately from offline replay
latency. Use `--overwrite` to deliberately replace existing captures.

A capture directory must contain all eight faults. For a single run, such as
the CI `oom-evidence` artifact, pass the JSON file directly to `--fixtures`.
No cluster is needed to replay it. The default remains the ten authored
fixtures. The overlap tie and missing-signal abstention are deliberate edge
cases and remain in that set.

Recording is opt-in on the kind evaluation deployment. Bundles contain raw
alerts and evidence. Review them before publishing.

## What I would do next

- Record and review a complete eight-fault capture set to publish with the replay results.
- Use the replay failures to tune signal freshness and tie-breaking. Re-run the comparison against larger local models.
- Add persistent reports and distributed trace export. The agent logs each investigation stage under its incident ID.

## Publish an incident summary to GitHub

Export a generated report, then preview the issue from your terminal:

```bash
kubectl --context kind-oncall -n oncall exec deployment/triage -- cat /reports/REPORT_ID.md > REPORT_ID.md
python3 -m triage.publish_issue REPORT_ID.md --repo OWNER/REPO
```

Replace `REPORT_ID` with the generated ID. After reviewing the summary, supply
`GITHUB_TOKEN` with Issues write access to the destination and repeat with
`--publish`. The command submits the incident ID and ranked cause titles.
The token stays in the operator's environment. Each publish creates an issue.
