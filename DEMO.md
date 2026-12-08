# On-call triage demo

Public URL is pending deployment. The Render Blueprint selects the Free web
service plan. Set `WEBHOOK_TOKEN` in Render, and use the assigned URL as
`DEMO_URL`. The app requires a configured token at startup. Requests to
`/health` and the three enabled demo cases do not send it.

## Reproduce the demo cases

```bash
curl -fsS "${DEMO_URL%/}/demo/container-memory"
curl -fsS "${DEMO_URL%/}/demo/queue-unavailable"
curl -fsS "${DEMO_URL%/}/demo/pool-timeouts"
```

The cases replay checked-in evidence for a container memory failure, a Redis
outage, and a database pool timeout. Responses include the expected cause, the
ranked hypotheses, server-side investigation time, and model token count.

## Measured local replay

Run `python3 -m triage.evaluate --mode rules --measure` for the ten saved
incidents. Add `--graph` to use LangGraph, as the public demo endpoints do.
A pass means the top-ranked cause matches the fixture. Latencies measure local
investigation only and use nearest-rank percentiles. The LangGraph run includes
the initial graph imports. Live HTTP timings are pending deployment.

| Rules execution | Top-1 pass rate | p50 | p95 | Model tokens | Token cost |
|---|---:|---:|---:|---:|---:|
| Sequential | 8/10 (80%) | 0.066 ms | 0.172 ms | 0 | $0.00 |
| LangGraph | 8/10 (80%) | 3.071 ms | 506.294 ms | 0 | $0.00 |

Both runs had 8/10 top-1 coverage, 8/10 command recommendation coverage,
and a Brier score of 0.0100 on covered cases. The eight issued predictions
scored 0.90, were correct, and had unverified recency. The other two cases
were abstentions.

Known replay failures:

- `overlapping-signals`: The fixture supplies no relative signal timing. Deploy
  and Redis tie at 0.75, and the agent declines to select a top cause.
- `missing-cause`: The fixture supplied no structured cause signal, so the
  agent abstained.

## Live kind fault benchmark

In a separate benchmark with the original scorer, rules ranked the expected cause first for **8/8**
injected faults, using one isolated kind cluster per fault and zero model tokens.
[Full evaluation logs](https://github.com/ahmed-145/oncall-triage-agent/actions/runs/45789046156).
