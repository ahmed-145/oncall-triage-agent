import os
import socket
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from triage.api import app
from triage.domain import Evidence

PAYLOAD = {"alerts": [{
    "status": "firing",
    "startsAt": "2026-01-01T00:00:00Z",
    "fingerprint": "demo",
    "labels": {"alertname": "ShopRestarting"},
}]}


@pytest.fixture(scope="module", autouse=True)
def require_testclient_socketpair():
    try:
        sender, receiver = socket.socketpair()
        with sender, receiver:
            sender.sendall(b"\x00")
            receiver.recv(1)
    except PermissionError:
        reason = "Starlette TestClient needs socketpair I/O, which this environment denies"
        if os.getenv("GITHUB_ACTIONS") == "true":
            pytest.fail(reason)
        pytest.skip(reason)


def test_webhook_auth_graph_and_report(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORT_DIR", str(tmp_path))
    monkeypatch.setenv("WEBHOOK_TOKEN", "demo")
    monkeypatch.setenv("TRIAGE_MODE", "rules")
    with TestClient(app) as client:
        assert client.post("/alerts", json=PAYLOAD).status_code == 401
        with patch("triage.api.collect", return_value=[
            Evidence("pods", PAYLOAD["alerts"][0]["startsAt"], "/pods", ("oom_killed",)),
        ]) as collect:
            headers = {"Authorization": "Bearer demo"}
            response = client.post("/alerts", json=PAYLOAD, headers=headers)
            assert response.status_code == 200
            assert client.post("/alerts", json=PAYLOAD, headers=headers).json() == response.json()
            collect.assert_called_once()
    report = tmp_path / response.json()["reports"][0]
    assert "exceeded its memory limit" in report.read_text()
    assert "awaiting human approval" in report.read_text()


@pytest.mark.parametrize("token", [None, "", "  "])
def test_webhook_token_required_at_startup(monkeypatch, token):
    if token is None:
        monkeypatch.delenv("WEBHOOK_TOKEN", raising=False)
    else:
        monkeypatch.setenv("WEBHOOK_TOKEN", token)
    with pytest.raises(RuntimeError, match="WEBHOOK_TOKEN must be set"), TestClient(app):
        pass


def test_public_health_and_fixture_demo(monkeypatch):
    monkeypatch.setenv("WEBHOOK_TOKEN", "test")
    monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}
        assert client.get("/demo/container-memory").status_code == 404
        monkeypatch.setenv("PUBLIC_DEMO", "1")
        for fixture, expected in (
            ("container-memory", "oom"),
            ("queue-unavailable", "redis-down"),
            ("pool-timeouts", "db-leak"),
        ):
            result = client.get(f"/demo/{fixture}")
            assert result.status_code == 200
            assert result.json()["hypotheses"][0][0] == expected
            assert result.json()["model_tokens"] == 0
            assert result.json()["recency_unverified"] == [expected]
        assert client.get("/demo/unknown").status_code == 404


def test_landing_page_matches_public_routes(monkeypatch):
    monkeypatch.setenv("WEBHOOK_TOKEN", "test")
    monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    with TestClient(app) as client:
        hidden = client.get("/")
        assert hidden.status_code == 200
        assert hidden.headers["content-type"].startswith("text/html")
        assert "/docs" in hidden.text
        assert "/demo/container-memory" not in hidden.text
        monkeypatch.setenv("PUBLIC_DEMO", "1")
        shown = client.get("/")
        assert shown.status_code == 200
        for case in ("container-memory", "queue-unavailable", "pool-timeouts"):
            assert f"/demo/{case}" in shown.text
