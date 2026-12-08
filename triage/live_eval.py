import argparse
import json
import re
import subprocess
import time
from pathlib import Path
from typing import cast

from triage.captures import write_capture
from triage.domain import CAUSES
from triage.engine import State
from triage.evaluate import TABLE, calibration, score, top_prediction
from triage.report_metadata import parse_report_metadata

REPORT_PARSE_ATTEMPTS = 3

KUBECTL = ["kubectl", "--context", "kind-oncall", "-n", "oncall"]
ALERTS = {
    "bad-deploy": "ShopHighErrorRate",
    "slow-query": "ShopHighLatency",
    "db-leak": "ShopDatabasePoolExhausted",
    "oom": "ShopRestarting",
    "crash-loop": "ShopRestarting",
    "redis-down": "ShopHighErrorRate",
    "dependency-timeout": "ShopHighErrorRate",
    "cpu-throttle": "ShopCPUThrottled",
}


def kubectl(*args: str) -> str:
    return subprocess.run([*KUBECTL, *args], check=True, stdout=subprocess.PIPE,
                          text=True, timeout=30).stdout


def rollout(name: str) -> None:
    kubectl("rollout", "status", f"deployment/{name}", "--timeout=25s")


def reports() -> set[str]:
    names = kubectl("exec", "deployment/triage", "--", "ls", "-1", "/reports").splitlines()
    return {name for name in names if re.fullmatch(r"[a-f0-9]{20}\.md", name)}


def parse_live_report(document: str, filename: str) -> State:
    try:
        metadata = parse_report_metadata(document)
        ranks = metadata.get("hypotheses")
        tokens = metadata.get("tokens")
        if (not isinstance(metadata.get("alert_name"), str)
                or not isinstance(metadata.get("model_status"), str)
                or type(tokens) is not int
                or not isinstance(ranks, list)
                or any(not isinstance(row, list) or len(row) != 2
                       or not isinstance(row[0], str) or row[0] not in CAUSES
                       or type(row[1]) not in (int, float) or not 0 <= row[1] <= 1
                       for row in ranks)):
            raise ValueError("invalid investigation fields in triage-eval footer")
        return cast(State, metadata)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{filename}: {exc}") from exc


def wait_for_report(previous: set[str], started: float, timeout: int,
                    alert: str) -> tuple[State, float, str | None]:
    parse_failures: dict[str, int] = {}
    while time.monotonic() - started < timeout:
        fresh = sorted(reports() - previous)
        for name in fresh:
            doc = kubectl("exec", "deployment/triage", "--", "cat", f"/reports/{name}")
            try:
                state = parse_live_report(doc, name)
            except ValueError:
                parse_failures[name] = parse_failures.get(name, 0) + 1
                if parse_failures[name] >= REPORT_PARSE_ATTEMPTS:
                    raise
                continue
            previous.add(name)
            parse_failures.pop(name, None)
            if state.get("alert_name") == alert:
                return state, (time.monotonic() - started) * 1000, name
        time.sleep(2)
    return {"hypotheses": [], "model_status": "no report", "tokens": 0}, timeout * 1000, None



def save_live_capture(directory: Path, fault_name: str, report: str, overwrite: bool) -> None:
    path = directory / f"{fault_name}.json"
    sidecar = report.removesuffix(".md") + ".evidence.json"
    for _ in range(10):
        if sidecar in kubectl("exec", "deployment/triage", "--", "ls", "-1", "/reports").splitlines():
            payload = json.loads(
                kubectl("exec", "deployment/triage", "--", "cat", f"/reports/{sidecar}")
            )
            write_capture(path, {**payload, "id": fault_name, "expected": fault_name},
                          overwrite=overwrite)
            return
        time.sleep(1)
    raise RuntimeError(f"{path}: evidence sidecar missing for {report}")

def fault(action: str, name: str | None = None) -> None:
    subprocess.run(["./faultctl", action, *([name] if name else [])], check=True, timeout=30)


def main() -> None:
    parser = argparse.ArgumentParser(description="Score injected faults on the kind demo")
    parser.add_argument("--mode", choices=("rules", "model", "hybrid"), default="rules")
    parser.add_argument("--fault", choices=tuple(CAUSES), action="append")
    parser.add_argument("--timeout", type=int, default=75)
    parser.add_argument("--require-top1", action="store_true")
    parser.add_argument("--require-model", action="store_true")
    parser.add_argument("--measure", action="store_true", help="Print calibration and coverage")
    parser.add_argument("--record", type=Path, metavar="DIR", help="Save live evidence bundles")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing captures")
    args = parser.parse_args()
    faults = args.fault or list(CAUSES)
    if args.overwrite and args.record is None:
        parser.error("--overwrite requires --record")
    if args.record is not None and not args.overwrite:
        for name in faults:
            path = args.record / f"{name}.json"
            if path.exists():
                parser.error(f"{path} already exists; use --overwrite to replace it")
    if args.require_model and args.mode == "rules":
        parser.error("--require-model requires --mode model or hybrid")
    rollout("triage")
    kubectl("set", "env", "deployment/triage", f"TRIAGE_MODE={args.mode}",
            f"CAPTURE_EVIDENCE={int(args.record is not None)}")
    rollout("triage")
    rows = []
    try:
        for index, name in enumerate(faults):
            fault("clear")
            rollout("redis")
            rollout("shop")
            if index:
                # The metric evidence uses a two-minute lookback.
                time.sleep(125)
            previous = reports()
            started = time.monotonic()
            fault("inject", name)
            state, elapsed_ms, report = wait_for_report(previous, started, args.timeout,
                                                         ALERTS[name])
            if args.record is not None:
                if report is None:
                    raise RuntimeError(f"{name}: no live report to capture")
                save_live_capture(args.record, name, report, args.overwrite)
            print(f"{name}: {state['hypotheses']} ({elapsed_ms / 1000:.1f}s, "
                  f"{state['model_status']})", flush=True)
            rows.append((name, state, elapsed_ms))
    finally:
        fault("clear")
    print(TABLE)
    print(f"| {args.mode} | {score(rows)} |")
    if args.measure:
        print(calibration(rows))
    if any(state["model_status"] == "no report" for _, state, _ in rows):
        raise SystemExit("At least one injected fault produced no report")
    if args.require_model and any(state["model_status"] != "used" for _, state, _ in rows):
        raise SystemExit("Ollama was unavailable on at least one fault")
    if args.require_top1 and any(
        (prediction := top_prediction(state)) is None or prediction[0] != expected
        for expected, state, _ in rows
    ):
        raise SystemExit("At least one injected fault was ranked incorrectly")


if __name__ == "__main__":
    main()
