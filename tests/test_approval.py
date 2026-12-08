from datetime import datetime

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from triage.api import ApprovalRequest, Notification, app, approve, reject, webhook
from triage.approval import incident_graph, resume, start, thread
from triage.domain import CAUSES, Evidence
from triage.engine import investigate

INCIDENT = "0123456789abcdef0123"
EVIDENCE = Evidence("pods", "", "/pods", ("oom_killed",))
TOKEN = "Bearer test"


def test_pending_checkpoint_contains_report_and_no_command(tmp_path):
    with incident_graph(tmp_path, INCIDENT, lambda: [EVIDENCE], "rules") as graph:
        state = start(graph, {"incident": INCIDENT})
        snapshot = graph.get_state(thread(INCIDENT))
        assert snapshot.next == ("approval",)
        assert snapshot.interrupts[0].value["incident"] == INCIDENT
        assert snapshot.values["report"] == state["report"]
    assert "awaiting human approval" in state["report"]
    assert CAUSES["oom"].command not in state["report"]
    assert (tmp_path / "checkpoints.sqlite").exists()


@pytest.fixture
def pending_incident(tmp_path, monkeypatch):
    timestamp = "2026-01-01T00:00:00Z"
    stamp = Evidence("pods", timestamp, "/pods", ("oom_killed",))
    monkeypatch.setenv("REPORT_DIR", str(tmp_path))
    monkeypatch.setenv("TRIAGE_MODE", "rules")
    monkeypatch.setattr(app.state, "webhook_token", "test", raising=False)
    monkeypatch.setattr("triage.api.collect", lambda: [stamp])
    notification = Notification.model_validate({"alerts": [{
        "status": "firing", "startsAt": timestamp, "fingerprint": "demo",
        "labels": {"alertname": "ShopRestarting"},
    }]})
    request = Request({"type": "http", "app": app})
    response = webhook(notification, request, TOKEN)
    report = tmp_path / response["reports"][0]
    return report, request


def test_approve_reopens_sqlite_and_records_decision(pending_incident):
    report, request = pending_incident
    details = ApprovalRequest(approver="on-call operator")
    with pytest.raises(HTTPException) as unauthorized:
        approve(report.stem, details, request, "")
    assert unauthorized.value.status_code == 401
    approved = approve(report.stem, details, request, TOKEN)
    assert datetime.fromisoformat(approved["decision"]["timestamp"]).tzinfo is not None
    assert approved["decision"]["action"] == "approved"
    assert approve(report.stem, details, request, TOKEN) == approved
    document = report.read_text()
    assert CAUSES["oom"].command in document
    assert "on-call operator" in document
    assert approved["decision"]["timestamp"] in document


def test_reject_finalises_without_releasing_command(pending_incident):
    report, request = pending_incident
    details = ApprovalRequest(approver="operator")
    rejected = reject(report.stem, details, request, TOKEN)
    assert rejected["decision"]["action"] == "rejected"
    assert rejected["decision"]["timestamp"] in report.read_text()
    assert CAUSES["oom"].command not in report.read_text()
    with pytest.raises(HTTPException) as conflict:
        approve(report.stem, details, request, TOKEN)
    assert conflict.value.status_code == 409


@pytest.mark.parametrize("records", [
    [],
    [Evidence("pods", "", "", ("oom_killed", "bad_config"))],
    [
        Evidence("alertmanager", "2026-01-01T00:06:00Z", ""),
        Evidence("pods", "2026-01-01T00:00:00Z", "", ("oom_killed",)),
    ],
])
def test_abstention_has_no_interrupt_or_command(tmp_path, records):
    with incident_graph(tmp_path, INCIDENT, lambda: records, "rules") as graph:
        state = start(graph, {"incident": INCIDENT})
        snapshot = graph.get_state(thread(INCIDENT))
        assert not snapshot.next
        assert not snapshot.interrupts
        with pytest.raises(ValueError, match="not awaiting approval"):
            resume(graph, INCIDENT, {"action": "approved", "approver": "operator", "timestamp": ""})
    assert "collect missing data" in state["report"]
    assert "awaiting human approval" not in state["report"]
    assert CAUSES["oom"].command not in state["report"]


def test_persisted_graph_pending_report_matches_rules_replay(tmp_path):
    def collect():
        return [EVIDENCE]

    with incident_graph(tmp_path, INCIDENT, collect, "rules") as graph:
        state = start(graph, {"incident": INCIDENT})
    sequential = investigate(INCIDENT, collect)
    assert state["report"] == sequential["report"]
    assert state["hypotheses"] == sequential["hypotheses"]
