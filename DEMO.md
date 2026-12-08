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

## Recorded responses

Taken against the production deployment on 8 December 2026:

```console
$ curl -s https://oncall-triage-agent.vercel.app/health
{"status":"ok"}

$ curl -s https://oncall-triage-agent.vercel.app/demo/container-memory
{"case":"container-memory","source":"replay","expected":"oom","hypotheses":[["oom",0.9]],"latency_ms":725.094,"model_tokens":0}

$ curl -s https://oncall-triage-agent.vercel.app/demo/queue-unavailable
{"case":"queue-unavailable","source":"replay","expected":"redis-down","hypotheses":[["redis-down",0.9]],"latency_ms":7.52,"model_tokens":0}

$ curl -s https://oncall-triage-agent.vercel.app/demo/pool-timeouts
{"case":"pool-timeouts","source":"replay","expected":"db-leak","hypotheses":[["db-leak",0.9]],"latency_ms":7.223,"model_tokens":0}
```

Every case ranked the expected cause first at 0.9 confidence, with zero model
tokens. `latency_ms` is the replay ranking time only, not the HTTP round trip.
An unknown case ID returns 404, and `/alerts` returns 401 without the webhook
token, so the public URL cannot make the service collect evidence.

## How it is deployed

`main.py` re-exports the FastAPI app from `triage/api.py`, which is the entry
point Vercel's Python runtime loads. Vercel runs the app as a function, so every
route is served from the same deployment, and it installs the dependencies
declared in `pyproject.toml`. These environment variables are set on the Vercel
project, not committed:

| Variable | Value | Why |
|---|---|---|
| `PUBLIC_DEMO` | `1` | Enables the read-only `/demo` routes |
| `TRIAGE_MODE` | `rules` | Rules ranking, no model call |
| `REPORT_DIR` | `/tmp/oncall-reports` | Writable report folder in the function |
| `WEBHOOK_TOKEN` | generated secret | Required by the app's startup check; only `/alerts` uses it |
