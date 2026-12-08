import argparse
import hashlib
import json
import os
import time
from pathlib import Path
from statistics import mean

from triage.evaluate import FIXTURES, load_fixtures, measurement, run_case, score, top_prediction

parser = argparse.ArgumentParser()
parser.add_argument("--model")
parser.add_argument("--live", type=Path, required=True)
args = parser.parse_args()
suites = {
    "authored": load_fixtures(FIXTURES),
    "live_captures": load_fixtures(args.live),
}
if args.model:
    os.environ["OLLAMA_MODEL"] = args.model
    start = time.monotonic()
    _, warmup, _ = run_case(suites["authored"][0], "model", False)
    print(json.dumps({"warmup_s": time.monotonic() - start,
                      "model": args.model, "status": warmup["model_status"]}), flush=True)

for mode in ("model", "hybrid") if args.model else ("rules",):
    for suite, cases in suites.items():
        rows = []
        for case in cases:
            expected, state, elapsed = run_case(case, mode, False)
            rows.append((expected, state, elapsed))
            print(json.dumps({
                "suite": suite, "mode": mode, "model": args.model,
                "case": case["id"], "expected": expected,
                "ranking": state["hypotheses"], "top": top_prediction(state),
                "model_status": state["model_status"], "tokens": state["tokens"],
                "ms": elapsed,
            }), flush=True)
        print(json.dumps({
            "summary": True, "suite": suite, "mode": mode, "model": args.model,
            **measurement(rows), "score": score(rows),
            "mean_ms": mean(elapsed for _, _, elapsed in rows),
            "models_used": sum(state["model_status"] == "used" for _, state, _ in rows),
            "fixture_sha256": hashlib.sha256(
                FIXTURES.read_bytes() if suite == "authored" else
                b"".join(path.read_bytes() for path in sorted(args.live.glob("*.json")))
            ).hexdigest(),
        }), flush=True)
        if args.model and any(state["model_status"] != "used" for _, state, _ in rows):
            raise SystemExit(f"{args.model}: incomplete model responses in {suite}/{mode}")
