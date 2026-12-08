import hashlib
import hmac
import json
import os
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from triage.captures import write_capture
from triage.domain import Evidence
from triage.engine import investigate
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


@app.post("/alerts")
def webhook(notification: Notification, request: Request,
            authorization: str = Header(default="")) -> dict:
    secret = request.app.state.webhook_token
    if not hmac.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401)
    folder = Path(os.getenv("REPORT_DIR", "reports"))
    folder.mkdir(parents=True, exist_ok=True)
    generated = []
    for alert in notification.alerts:
        if alert.status != "firing":
            continue
        incident = hashlib.sha256(f"{alert.fingerprint}|{alert.startsAt}".encode()).hexdigest()[:20]
        target = folder / f"{incident}.md"
        if not target.exists():
            started = time.monotonic()

            alert_name = alert.labels.get("alertname", "")[:120]
            trigger = Evidence("alertmanager", alert.startsAt, "", detail=alert_name)

            def evidence(event: Evidence = trigger) -> list[Evidence]:
                return [event, *collect()]

            state = investigate(incident, evidence, os.getenv("TRIAGE_MODE", "hybrid"),
                                graph=True, tool_calls=len(TOOLS), alert_name=alert_name)
            with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as handle:
                handle.write(state["report"])
            temporary = Path(handle.name)
            try:
                target.hardlink_to(temporary)
            except FileExistsError:
                pass
            else:
                DURATION.observe(time.monotonic() - started)
                TOKENS.inc(state["tokens"])
                INVESTIGATIONS.labels(state["model_status"]).inc()
                if os.getenv("CAPTURE_EVIDENCE") == "1":
                    write_capture(target.with_suffix(".evidence.json"), {
                        "schema_version": 1,
                        "alert": alert.model_dump(),
                        "evidence": [asdict(entry) for entry in state["evidence"]],
                        "report_path": str(target),
                        "recorded_at": datetime.now(UTC).isoformat(),
                        "alert_to_report_ms": state.get("alert_to_report_ms"),
                    })
            finally:
                temporary.unlink()
        generated.append(target.name)
    return {"reports": generated}
