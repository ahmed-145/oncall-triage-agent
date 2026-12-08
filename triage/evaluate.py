import argparse
import json
import time
from math import ceil
from pathlib import Path
from statistics import mean
from typing import Any

from triage.captures import captured_evidence, load_capture
from triage.domain import CAUSES, CONFIDENT_THRESHOLD, Evidence
from triage.engine import State, investigate

TABLE = ("| Mode | Top 1 | Top 3 | Confident and wrong | Mean ms | Mean alert-to-report ms | "
         "Live calls | Tokens | Cost | Model used |\n"
         "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "replay.json"


def top_prediction(state: State) -> tuple[str, float] | None:
    ranks = state["hypotheses"]
    return ranks[0] if ranks and not state.get("top_tied") else None


def calibration(rows: list[tuple[str, State, float]]) -> str:
    outcomes = [(confidence, cause == expected) for expected, state, _ in rows
                if (prediction := top_prediction(state)) is not None
                for cause, confidence in [prediction]]
    confident = sum(value >= CONFIDENT_THRESHOLD for value, _ in outcomes)
    brier = f"{mean((value - hit) ** 2 for value, hit in outcomes):.4f}" if outcomes else "—"
    lines = [
        (f"Top-1 coverage: {len(outcomes)}/{len(rows)}. "
        f"Command recommendation coverage: {confident}/{len(rows)}. "
         f"Brier (covered cases): {brier}."),
        "",
        "| Confidence bin | Count | Mean confidence | Top-1 hit rate |",
        "|---|---:|---:|---:|",
    ]
    for low, high in ((0.0, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.0)):
        bucket = [(value, hit) for value, hit in outcomes
                  if low <= value < high or value == high == 1.0]
        confidence = f"{mean(value for value, _ in bucket):.1%}" if bucket else "—"
        accuracy = f"{mean(hit for _, hit in bucket):.1%}" if bucket else "—"
        bracket = "]" if high == 1.0 else ")"
        lines.append(f"| [{low:.1f}, {high:.1f}{bracket} | {len(bucket)} | "
                     f"{confidence} | {accuracy} |")
    return "\n".join(lines)


def score(rows: list[tuple[str, State, float]]) -> str:
    hypotheses = [state["hypotheses"] for _, state, _ in rows]
    predictions = [top_prediction(state) for _, state, _ in rows]
    correct = [bool(prediction and prediction[0] == expected)
               for (expected, _, _), prediction in zip(rows, predictions, strict=True)]
    top_three = [expected in [key for key, _ in ranks[:3]]
                 for (expected, _, _), ranks in zip(rows, hypotheses, strict=True)]
    false_confidence = [bool(prediction and prediction[1] >= CONFIDENT_THRESHOLD and not hit)
                        for prediction, hit in zip(predictions, correct, strict=True)]
    used = sum(state["model_status"] == "used" for _, state, _ in rows)
    tokens = sum(state["tokens"] for _, state, _ in rows)
    alert_latencies = [state["alert_to_report_ms"] for _, state, _ in rows
                       if state.get("alert_to_report_ms") is not None]
    alert_ms = f"{mean(alert_latencies):.2f}" if alert_latencies else "—"
    return (f"{mean(correct):.0%} | {mean(top_three):.0%} | "
            f"{mean(false_confidence):.0%} | {mean(ms for _, _, ms in rows):.2f} | {alert_ms} | "
            f"{mean(state.get('tool_calls', 0) for _, state, _ in rows):.1f} | {tokens} | $0.00 | {used}/{len(rows)}")



def measurement(rows: list[tuple[str, State, float]]) -> dict[str, int | float]:
    durations = sorted(elapsed for _, _, elapsed in rows)
    count = len(rows)
    passed = sum(prediction[0] == expected
                 for expected, state, _ in rows if (prediction := top_prediction(state)) is not None)
    return {
        "cases": count,
        "passed": passed,
        "pass_rate": passed / count,
        "p50_ms": durations[ceil(0.50 * count) - 1],
        "p95_ms": durations[ceil(0.95 * count) - 1],
        "model_tokens": sum(state["tokens"] for _, state, _ in rows),
        "token_cost_usd": 0,
    }


def run_case(case: dict[str, Any], mode: str, graph: bool) -> tuple[str, State, float]:
    captured = "evidence" in case
    if captured:
        evidence = captured_evidence(case)
    else:
        evidence = [Evidence("fixture", "2026-01-01T00:00:00Z", f"fixtures/replay.json#{case['id']}",
                             tuple(case["signals"]), case["detail"])]
    started = time.monotonic()
    state = investigate(case["id"], lambda: evidence, mode, graph=graph)
    elapsed = (time.monotonic() - started) * 1000
    if captured:
        # Report-generation wall time now is unrelated to the historical alert.
        state.pop("alert_to_report_ms", None)
        recorded_latency = case.get("alert_to_report_ms")
        if isinstance(recorded_latency, int | float) and not isinstance(recorded_latency, bool):
            state["alert_to_report_ms"] = recorded_latency
    return case["expected"], state, elapsed


def load_fixtures(path: Path) -> list[dict[str, Any]]:
    if path.is_dir():
        return [load_capture(path / f"{fault}.json") for fault in CAUSES]
    if path.is_file():
        raw = json.loads(path.read_text())
        if isinstance(raw, dict):
            return [load_capture(path)]
        if isinstance(raw, list) and raw:
            return raw
    raise ValueError(f"{path}: expected authored fixtures, a capture, or a capture directory")


def main() -> None:
    parser = argparse.ArgumentParser(description="Score saved incident evidence")
    parser.add_argument("--graph", action="store_true")
    parser.add_argument("--mode", choices=("rules", "model", "hybrid"))
    parser.add_argument("--require-model", action="store_true")
    parser.add_argument("--measure", action="store_true", help="Print measured percentile and pass data")
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    args = parser.parse_args()
    try:
        cases = load_fixtures(args.fixtures)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(TABLE)
    incomplete = False
    measured = []
    for mode in (args.mode,) if args.mode else ("rules", "model", "hybrid"):
        rows = [run_case(case, mode, args.graph) for case in cases]
        print(f"| {mode} | {score(rows)} |")
        if args.measure:
            measured.append((mode, rows))
        if mode != "rules" and any(state["model_status"] != "used" for _, state, _ in rows):
            incomplete = True
    for mode, rows in measured:
        print(f"\n{mode} calibration")
        print(json.dumps({"mode": mode, **measurement(rows)}))
        print(calibration(rows))
    if args.require_model and incomplete:
        raise SystemExit("The model was unavailable on at least one fixture")


if __name__ == "__main__":
    main()
