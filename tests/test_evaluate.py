import time

import pytest

from triage.domain import Evidence
from triage.engine import State, investigate
from triage.evaluate import calibration, measurement, score
from triage.live_eval import REPORT_PARSE_ATTEMPTS, wait_for_report


def test_scoring_counts_top_one_top_three_and_confident_errors():
    runs: list[tuple[str, State, float]] = [
        ("oom", {"hypotheses": [("oom", 0.9)], "model_status": "disabled", "tokens": 0}, 10),
        ("oom", {"hypotheses": [("db-leak", 0.8), ("oom", 0.7)],
                 "model_status": "used", "tokens": 10}, 20),
        ("oom", {"hypotheses": [("db-leak", 0.79), ("slow-query", 0.7),
                                ("bad-deploy", 0.6), ("oom", 0.5)],
                 "model_status": "used", "tokens": 15}, 30),
        ("oom", {"hypotheses": [], "model_status": "disabled", "tokens": 0}, 40),
    ]
    assert score(runs).split(" | ") == [
        "25%", "50%", "25%", "25.00", "—", "0.0", "25", "$0.00", "2/4",
    ]


def test_langgraph_matches_sequential_report_and_hypotheses():
    records = [
        Evidence("pods", "2026-01-01T00:00:00Z", "/pods", ("oom_killed",)),
        Evidence("logs", "2026-01-01T00:00:01Z", "/logs", error=True),
    ]

    def collect() -> list[Evidence]:
        return records

    sequential = investigate("parity", collect, "rules")
    graph = investigate("parity", collect, "rules", graph=True)
    assert sequential["hypotheses"] == graph["hypotheses"] == [("oom", 0.90)]
    assert sequential["report"] == graph["report"]


def test_measurement_reports_nearest_rank_percentiles():
    rows: list[tuple[str, State, float]] = [
        ("oom", {"hypotheses": [("oom", 0.9)], "tokens": 0}, float(i))
        for i in reversed(range(1, 21))
    ]
    assert measurement(rows) == {
        "cases": 20, "passed": 20, "pass_rate": 1.0, "p50_ms": 10.0,
        "p95_ms": 19.0, "model_tokens": 0, "token_cost_usd": 0,
    }


def test_calibration_reports_coverage_and_excludes_ties_from_brier():
    rows: list[tuple[str, State, float]] = [
        ("oom", {"hypotheses": [("oom", 0.85)]}, 1.0),
        ("redis-down", {"hypotheses": [("bad-deploy", 0.68)]}, 1.0),
        ("redis-down", {"hypotheses": [("redis-down", 0.53), ("bad-deploy", 0.53)],
                       "top_tied": True}, 1.0),
        ("slow-query", {"hypotheses": []}, 1.0),
    ]
    result = calibration(rows)
    assert "Top-1 coverage: 2/4" in result
    assert "Command recommendation coverage: 1/4" in result
    assert "Brier (covered cases): 0.2425" in result
    assert "| [0.6, 0.8) | 1 | 68.0% | 0.0% |" in result


def test_confident_wrong_counts_a_unique_incorrect_prediction():
    rows: list[tuple[str, State, float]] = [
        ("redis-down", {"hypotheses": [("bad-deploy", 0.90)], "model_status": "disabled",
                        "tokens": 0, "recency_unverified": ["bad-deploy"]}, 1.0),
    ]
    assert score(rows).split(" | ")[:3] == ["0%", "0%", "100%"]


@pytest.mark.parametrize("broken", [
    '<!-- triage-eval {"alert_name":"before --> after"} -->',
    '<!-- triage-eval {"alert_name":',
    '<!-- triage-eval {"alert_name": 42} -->',
    '<!-- triage-eval [] -->',
    '<!-- triage-eval {} -->\n<!-- triage-eval {} -->',
    '# Incident report\n',
])
def test_live_eval_rejects_persistently_corrupted_footer(monkeypatch, broken):
    filename = "0123456789abcdef0123.md"
    reads = []

    def read_report(*args):
        reads.append(args[-1])
        return broken

    monkeypatch.setattr("triage.live_eval.reports", lambda: {filename})
    monkeypatch.setattr("triage.live_eval.kubectl", read_report)
    monkeypatch.setattr("triage.live_eval.time.sleep", lambda _: None)
    with pytest.raises(ValueError, match=rf"{filename}: .*triage-eval"):
        wait_for_report(set(), time.monotonic(), 1, "ShopRestarting")
    assert reads == [f"/reports/{filename}"] * REPORT_PARSE_ATTEMPTS


def test_live_eval_retries_a_report_until_the_footer_is_complete(monkeypatch):
    filename = "0123456789abcdef0123.md"
    footer = ('<!-- triage-eval {"alert_name":"ShopRestarting","model_status":"disabled",'
              '"tokens":0,"hypotheses":[["oom",0.9]]} -->')
    snapshots = iter([footer[:25], footer])
    monkeypatch.setattr("triage.live_eval.reports", lambda: {filename})
    monkeypatch.setattr("triage.live_eval.kubectl", lambda *args: next(snapshots))
    monkeypatch.setattr("triage.live_eval.time.sleep", lambda _: None)
    seen: set[str] = set()

    state, _, report = wait_for_report(seen, time.monotonic(), 1, "ShopRestarting")

    assert report == filename
    assert state["hypotheses"] == [["oom", 0.9]]
    assert seen == {filename}
