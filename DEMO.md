# Live demo

The API runs on Vercel's free tier, with no payment method on the account:
**https://oncall-triage-agent.vercel.app**

Three replay endpoints serve incidents checked into `fixtures/replay.json` and
rank them with the rules engine. They need no webhook token, no cluster, and no
model endpoint, so anyone can run them.

```bash
curl -s https://oncall-triage-agent.vercel.app/health
curl -s https://oncall-triage-agent.vercel.app/demo/container-memory
curl -s https://oncall-triage-agent.vercel.app/demo/queue-unavailable
curl -s https://oncall-triage-agent.vercel.app/demo/pool-timeouts
```

Each `/demo/<case>` response carries the expected cause, the ranked hypotheses
with scores, the replay latency, and the model token count (zero in rules mode).

## How it is deployed

`main.py` re-exports the FastAPI app from `triage/api.py`, which is the entry
point Vercel's Python runtime loads. `requirements.txt` supplies the
dependencies and Vercel runs the app as a function, so every route is served
from the same deployment. The environment variables below are set on the Vercel
project, not committed:

| Variable | Value | Why |
|---|---|---|
| `PUBLIC_DEMO` | `1` | Enables the read-only `/demo` routes |
| `TRIAGE_MODE` | `rules` | Rules ranking, no model call |
| `REPORT_DIR` | `/tmp/oncall-reports` | Writable report folder in the function |
| `WEBHOOK_TOKEN` | generated secret | Required by the app's startup check; only `/alerts` uses it |

`/alerts` stays closed without that token, so the public URL cannot be used to
make the service collect evidence.
