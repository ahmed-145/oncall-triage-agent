from dataclasses import asdict

import pytest

from triage.captures import load_capture, write_capture
from triage.domain import Evidence
from triage.engine import investigate
from triage.evaluate import load_fixtures, run_case


def test_capture_preserves_rank_and_evidence_fields(tmp_path):
    timestamp = "2026-01-01T00:05:00Z"
    evidence = [
        Evidence("alertmanager", timestamp, "", detail="ShopRestarting"),
        Evidence("pods", timestamp, "/pods", ("oom_killed",), "OOMKilled"),
        Evidence("loki", timestamp, "/query", detail="Query failed", error=True),
    ]
    path = tmp_path / "oom.json"
    data = {
        "schema_version": 1,
        "id": "oom",
        "expected": "oom",
        "alert": {"startsAt": timestamp},
        "evidence": [asdict(item) for item in evidence],
        "report_path": "/reports/incident.md",
        "recorded_at": timestamp,
        "alert_to_report_ms": 123,
    }
    write_capture(path, data)
    with pytest.raises(FileExistsError):
        write_capture(path, data)
    write_capture(path, data, overwrite=True)
    _, replay, _ = run_case(load_fixtures(path)[0], "rules", False)
    live = investigate("oom", lambda: evidence)
    assert replay["hypotheses"] == live["hypotheses"]
    assert replay["evidence"] == evidence
    assert replay["alert_to_report_ms"] == 123


def test_invalid_capture_and_missing_fault_name_the_file(tmp_path):
    bad_path = tmp_path / "oom.json"
    bad_path.write_text('{"schema_version": 1, "id": "oom", "expected": "oom", "evidence": null}')
    with pytest.raises(ValueError, match=r"oom\.json:"):
        load_capture(bad_path)
    with pytest.raises(ValueError, match=r"bad-deploy\.json:"):
        load_fixtures(tmp_path)


def test_webhook_records_the_winning_report_evidence(tmp_path, monkeypatch):
    import json

    from starlette.requests import Request

    from triage.api import Notification, app, webhook

    timestamp = "2026-01-01T00:05:00Z"
    monkeypatch.setenv("CAPTURE_EVIDENCE", "1")
    monkeypatch.setenv("REPORT_DIR", str(tmp_path))
    monkeypatch.setenv("TRIAGE_MODE", "rules")
    monkeypatch.setattr(app.state, "webhook_token", "test", raising=False)
    monkeypatch.setattr(
        "triage.api.collect",
        lambda: [Evidence("pods", timestamp, "/pods", ("oom_killed",))],
    )
    alert = {
        "status": "firing",
        "startsAt": timestamp,
        "fingerprint": "demo",
        "labels": {"alertname": "ShopRestarting"},
        "annotations": {"summary": "Demo memory incident"},
    }
    notification = Notification.model_validate({"alerts": [alert]})
    request = Request({"type": "http", "app": app})
    result = webhook(notification, request, "Bearer test")
    assert webhook(notification, request, "Bearer test") == result
    report = tmp_path / result["reports"][0]
    capture = json.loads(report.with_suffix(".evidence.json").read_text())
    assert capture["alert"] == alert
    assert capture["report_path"] == str(report)
    assert [item["source"] for item in capture["evidence"]] == ["alertmanager", "pods"]
