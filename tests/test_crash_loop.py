from pathlib import Path
from urllib.error import HTTPError

from triage import tools
from triage.captures import load_capture
from triage.engine import investigate
from triage.evaluate import run_case


def test_live_crash_loop_report():
    capture = load_capture(Path(__file__).parent / "fixtures" / "crash-loop.json")
    _, state, _ = run_case(capture, "rules", graph=False)
    pod = next(item for item in state["evidence"]
               if item.source == "pods" and "crash_loop" in item.signals)
    assert pod.restart_count is not None and pod.restart_count >= 2
    assert pod.exit_code == 78
    assert pod.termination_reason == "Error"
    assert pod.ready is False
    assert any(item.source == "previous_logs" and "bad_configuration" in item.detail
               for item in state["evidence"])
    assert any(item.source == "events" and "crash_loop" in item.signals
               for item in state["evidence"])
    assert state["hypotheses"][0][0] == "crash-loop"
    report = state["report"]
    assert "crash loop" in report.lower()
    assert f"restart count {pod.restart_count}" in report
    assert "exit code 78" in report


def test_backoff_without_previous_logs_does_not_guess_configuration(monkeypatch):
    pod = "shop-test"
    metadata = {"name": pod, "creationTimestamp": "2026-01-01T00:00:00Z"}
    status = {"name": "shop", "restartCount": 3, "ready": False,
              "state": {"running": {}},
              "lastState": {"terminated": {"reason": "Error", "exitCode": 1}}}
    event = {"metadata": metadata, "involvedObject": {"name": pod}, "reason": "BackOff",
             "message": "Back-off restarting failed container shop"}

    def fetch(link, *args):
        if "/events?" in link:
            return {"items": [event]}
        return {"items": [{"metadata": metadata, "status": {"containerStatuses": [status]}}]}

    def unavailable(request, **kwargs):
        assert "previous=true" in request.full_url
        raise HTTPError(request.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(Path, "read_text", lambda self: "token")
    monkeypatch.setattr(tools.ssl, "create_default_context", lambda **kwargs: None)
    monkeypatch.setattr(tools, "fetch", fetch)
    monkeypatch.setattr(tools, "urlopen", unavailable)
    evidence = tools.call("k8s_get") + tools.call("k8s_events")
    assert any(item.source == "events" and "crash_loop" in item.signals for item in evidence)
    state = investigate("test", lambda: evidence, alert_name="ShopRestarting")
    assert not state["hypotheses"]
    assert "crash loop" in state["report"]
    assert "exit code 1" in state["report"]
    assert "previous_logs" in state["report"]
    assert "Could not verify" in state["report"]
