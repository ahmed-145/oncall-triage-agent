import hashlib
import hmac
import json
import os
import re
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from triage.approval import incident_graph, resume, start
from triage.captures import write_capture
from triage.domain import Evidence
from triage.engine import Decision
from triage.evaluate import FIXTURES, run_case
from triage.tools import TOOLS, collect


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    token = os.getenv("WEBHOOK_TOKEN")
    if not token or not token.strip():
        raise RuntimeError("WEBHOOK_TOKEN must be set before starting triage")
    app.state.webhook_token = token
    yield


app = FastAPI(lifespan=lifespan)
DURATION = Histogram("triage_investigation_duration_seconds", "Investigation duration")
TOKENS = Counter("triage_model_tokens_total", "Model tokens")
INVESTIGATIONS = Counter("triage_investigations_total", "Reports by model status", ["model"])


class Alert(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: Literal["firing", "resolved"]
    startsAt: str = Field(max_length=64)
    fingerprint: str = Field(max_length=128)
    labels: dict[str, str] = Field(max_length=30)


class Notification(BaseModel):
    alerts: list[Alert] = Field(max_length=20)


@app.get("/health")
@app.get("/healthz")
def health() -> dict[str, str]:
    return {"status": "ok"}


DEMO_CASES = frozenset({"container-memory", "queue-unavailable", "pool-timeouts"})

DEMO_SUMMARY = {
    "container-memory": "a pod killed for exceeding its memory limit",
    "queue-unavailable": "the order queue refusing connections",
    "pool-timeouts": "a database connection pool exhausted by a leak",
}

LANDING = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>oncall-triage-agent</title>
<style>
:root { color-scheme: light dark; }
body { margin: 0; padding: 2.5rem 1.25rem 3rem; background: #fcfcfc; color: #1b1b1f;
  font: 16px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }
main { max-width: 42rem; margin: 0 auto; }
h1 { margin: 0 0 .4rem; font-size: 1.55rem; letter-spacing: -.01em; }
.lede { margin: 0 0 1.6rem; color: #4b4b52; }
h2 { margin: 2rem 0 .55rem; font-size: .78rem; text-transform: uppercase;
  letter-spacing: .09em; color: #6d6d75; }
ul { margin: 0; padding-left: 1.1rem; }
li { margin: .32rem 0; }
code { padding: .08rem .32rem; border-radius: 3px; background: #eeeef0; font-size: .88em;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
a { color: #0b57d0; }
footer { margin-top: 2.4rem; padding-top: 1rem; border-top: 1px solid #e6e6e9;
  font-size: .85rem; color: #6d6d75; }
@media (prefers-color-scheme: dark) {
  body { background: #131316; color: #e9e9ec; }
  .lede, footer { color: #a6a6ae; }
  h2 { color: #8f8f97; }
  code { background: #232327; }
  a { color: #8ab4f8; }
  footer { border-top-color: #2a2a2f; }
}
</style>
</head>
<body>
<main>
<h1>oncall-triage-agent</h1>
<p class="lede">A Kubernetes incident triage agent. Alertmanager posts an alert; the service
collects read-only evidence from Prometheus, Loki and the Kubernetes API, ranks the likely
causes with fixed rules, and writes a Markdown report with a proposed command and a rollback
for a human to review. It does not run the command.</p>

<h2>Read the API</h2>
<ul>
  <li><a href="/docs">/docs</a>: the interactive FastAPI reference for every route</li>
  <li><a href="https://github.com/ahmed-145/oncall-triage-agent">Source, runbooks and the full
  benchmark on GitHub</a></li>
</ul>

<h2>Replay demo</h2>
{{DEMO}}

<h2>Results</h2>
<p>These numbers come from the repo's own benchmark, not from this page. On eight injected
faults in a live kind cluster the rules ranked the expected cause first in all eight, with a
mean alert-to-report time of 1.67 s and zero model tokens. On the ten replay fixtures they
scored 8 of 10 top-1 and 9 of 10 top-3. The optional local model scored lower on both suites.
The README has the tables, the two replay failures and the reasoning behind them.</p>

<h2>About this deployment</h2>
<p>This is a free Vercel deployment: replay cases only, no cluster and no model.
<code>POST /alerts</code> requires a webhook token, so the public URL cannot make the service
collect evidence.</p>

<footer>FastAPI and Python. <a href="/health">/health</a> returns
<code>{"status":"ok"}</code>.</footer>
</main>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index() -> str:
    if os.getenv("PUBLIC_DEMO") == "1":
        items = "".join(
            f'<li><a href="/demo/{case}">{case}</a>: {summary}</li>'
            for case, summary in DEMO_SUMMARY.items()
        )
        demo = (
            "<p>Three incidents checked into <code>fixtures/replay.json</code>, ranked by the "
            "rules engine with no cluster and no model. Each response carries the expected "
            "cause, the ranked hypotheses with scores, the replay latency and the token count."
            f"</p><ul>{items}</ul>"
        )
    else:
        demo = (
            "<p>The replay routes are off in this instance. Set <code>PUBLIC_DEMO=1</code> to "
            "serve them.</p>"
        )
    return LANDING.replace("{{DEMO}}", demo)




@app.get("/demo/{case_id}")
def demo(case_id: str) -> dict:
    if os.getenv("PUBLIC_DEMO") != "1" or case_id not in DEMO_CASES:
        raise HTTPException(404)
    cases = json.loads(FIXTURES.read_text())
    case = next(item for item in cases if item["id"] == case_id)
    expected, state, elapsed = run_case(case, "rules", graph=True)
    return {
        "case": case_id,
        "source": "replay",
        "expected": expected,
        "hypotheses": state["hypotheses"],
        "recency_unverified": state["recency_unverified"],
        "latency_ms": round(elapsed, 3),
        "model_tokens": state["tokens"],
    }


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def require_token(request: Request, authorization: str) -> None:
    secret = request.app.state.webhook_token
    if not hmac.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401)


def write_report(target: Path, report: str) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                     delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(report)
            handle.close()
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


@app.post("/alerts")
def webhook(notification: Notification, request: Request,
            authorization: str = Header(default="")) -> dict:
    require_token(request, authorization)
    folder = Path(os.getenv("REPORT_DIR", "reports"))
    generated = []
    for alert in notification.alerts:
        if alert.status != "firing":
            continue
        incident = hashlib.sha256(f"{alert.fingerprint}|{alert.startsAt}".encode()).hexdigest()[:20]
        target = folder / f"{incident}.md"
        started = time.monotonic()
        alert_name = alert.labels.get("alertname", "")[:120]
        trigger = Evidence("alertmanager", alert.startsAt, "", detail=alert_name)

        def evidence(event: Evidence = trigger) -> list[Evidence]:
            return [event, *collect()]

        with incident_graph(folder, incident, evidence, os.getenv("TRIAGE_MODE", "hybrid")) as graph:
            if not target.exists():
                state = start(graph, {"incident": incident, "alert_name": alert_name,
                                      "tool_calls": len(TOOLS)})
                if os.getenv("CAPTURE_EVIDENCE") == "1":
                    sidecar = target.with_suffix(".evidence.json")
                    if not sidecar.exists():
                        write_capture(sidecar, {
                            "schema_version": 1,
                            "alert": alert.model_dump(),
                            "evidence": [asdict(entry) for entry in state["evidence"]],
                            "report_path": str(target),
                            "recorded_at": datetime.now(UTC).isoformat(),
                            "alert_to_report_ms": state.get("alert_to_report_ms"),
                        })
                write_report(target, state["report"])
                DURATION.observe(time.monotonic() - started)
                TOKENS.inc(state["tokens"])
                INVESTIGATIONS.labels(state["model_status"]).inc()
        generated.append(target.name)
    return {"reports": generated}


class ApprovalRequest(BaseModel):
    approver: str = Field(min_length=1, max_length=120, pattern=r"\S")


def decide(incident: str, action: Literal["approved", "rejected"], details: ApprovalRequest,
           request: Request, authorization: str) -> dict:
    require_token(request, authorization)
    if not re.fullmatch(r"[a-f0-9]{20}", incident):
        raise HTTPException(404, "Unknown incident")
    folder = Path(os.getenv("REPORT_DIR", "reports"))
    if not (folder / "checkpoints.sqlite").is_file():
        raise HTTPException(404, "Unknown incident")
    decision: Decision = {"action": action, "approver": details.approver.strip(),
                          "timestamp": datetime.now(UTC).isoformat()}
    with incident_graph(folder, incident, list, "rules") as graph:
        try:
            state = resume(graph, incident, decision)
        except KeyError as exc:
            raise HTTPException(404, "Unknown incident") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        write_report(folder / f"{incident}.md", state["report"])
    return {"incident": incident, "decision": state["decision"]}


@app.post("/incidents/{incident}/approve")
def approve(incident: str, details: ApprovalRequest, request: Request,
            authorization: str = Header(default="")) -> dict:
    return decide(incident, "approved", details, request, authorization)


@app.post("/incidents/{incident}/reject")
def reject(incident: str, details: ApprovalRequest, request: Request,
           authorization: str = Header(default="")) -> dict:
    return decide(incident, "rejected", details, request, authorization)
