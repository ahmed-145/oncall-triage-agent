# oncall-triage-agent

A Kubernetes incident triage demo. Alertmanager sends alerts to a FastAPI service that collects read-only evidence, ranks likely causes, and writes a Markdown report with a proposed command and rollback for human review.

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

Set `WEBHOOK_TOKEN` before starting the FastAPI service outside the provided
demo deployment. Startup fails if the token is missing or blank.

## Evaluate

```bash
make replay
make eval EVAL_ARGS='--fault oom'
make eval
```

Replay uses ten authored fixtures, including one case with stale signals and one with missing evidence. The live harness injects eight faults and reads the first matching new report per fault. It measures injection-to-observation and alert-to-report time separately. It waits for telemetry to settle between faults and clears injected configuration when the run exits.

**Measured replay results** from ten fixtures with Ollama and `qwen2.5:0.5b` on a GitHub Actions CPU runner. Confident-and-wrong counts wrong top-ranked causes scoring at least 0.8. These confidence scores are heuristics.

| Mode | Top 1 | Top 3 | Confident and wrong | Mean latency | Total tokens | Model used |
|---|---:|---:|---:|---:|---:|---:|
| Rules | 80% | 90% | 10% | 0.07 ms | 0 | 0/10 |
| Model | 20% | 40% | 0% | 911.07 ms | 1,605 | 10/10 |
| Hybrid | 80% | 90% | 10% | 772.67 ms | 1,691 | 10/10 |

The local rules replay passed **8/10 (80% top-1)**. It used zero model tokens
and incurred $0 in API charges. The live kind benchmark below used eight
injected faults. The replay suite includes two additional fixtures.

Known rules replay failures:

- `overlapping-signals`: Both causes scored 0.9. The fixed rule order ranked
  the stale deploy signal first and Redis second.
- `missing-cause`: The fixture supplied no structured cause signal, so the
  agent abstained instead of guessing a slow database query.

With Ollama unavailable, hybrid also scored 80% top-1 and 90% top-3.
The model alone missed eight top-ranked causes in the Ollama replay. Hybrid
matched the rules result and added latency. [Ollama replay logs](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/45789046156/job/139803111628).

**Live kind results** from one isolated cluster per fault. Rules ranked the expected cause first in all eight cases. Top-3 was 8/8, confident-and-wrong was 0/8, and each investigation used five tools and zero model tokens. [Full evaluation logs](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/45789046156).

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

### Live Ollama comparison

The benchmark ran each of the eight faults in its own kind cluster for each mode. Both model modes used Ollama with `qwen2.5:0.5b`. Each report used five evidence calls and incurred $0 in API charges. Reproduce the run from the **Full evaluation** workflow or run `make eval` once per mode against a cluster configured with Ollama. [Benchmark logs](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/45801257559).

| Mode | Top 1 | Top 3 | Confident and wrong | Mean injection to observation | Mean alert to report | Total tokens | Model used |
|---|---:|---:|---:|---:|---:|---:|---:|
| rules | 8/8 | 8/8 | 0/8 | 35.0 s | 1.58 s | 0 | 0/8 |
| model | 1/8 | 3/8 | 0/8 | 32.2 s | 2.90 s | 1283 | 8/8 |
| hybrid | 8/8 | 8/8 | 0/8 | 34.0 s | 3.63 s | 1356 | 8/8 |

Hybrid matched rules-only accuracy and took longer from alert to report. Model-only missed the top cause on seven of eight faults.

## Decisions and limits

- The [triage role](ops/rbac.yaml) permits reading pods, events, and ReplicaSets in the demo namespace. Evidence collection uses fixed PromQL, LogQL, and Kubernetes queries. The [MCP server](triage/mcp_server.py) exposes the same five tools over stdio.
- The model receives allowlisted structured signals and candidate IDs. External logs and alert labels stay in the report. Hybrid mode only reorders candidates already supported by the rules, and all proposed commands come from a fixed catalogue. Approval happens outside the agent by reviewing the report before running a command.
- Reports use an ephemeral volume in the agent pod. Run `make export-reports` to copy them to local `reports/` before replacing the pod. Credentials and the monitoring configuration are for the local demo.
- Alerts and evidence can overlap while the system recovers. The rules use short windows and a fixed tie order. The demo covers one namespace and one kind node.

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
  Alert-to-report starts at the alert timestamp. The linear LangGraph workflow
  and MCP server demonstrate their integration points.

## What I would do next

- Capture real evidence from each injected fault and use those snapshots for replay.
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
