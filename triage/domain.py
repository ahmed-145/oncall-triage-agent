from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

RUNBOOKS = Path(__file__).resolve().parents[1] / "runbooks"


@dataclass(frozen=True)
class Cause:
    title: str
    signals: tuple[str, ...]
    command: str
    rollback: str = "Reapply the previously reviewed configuration if recovery fails."


CAUSES = {
    "bad-deploy": Cause("New shop deployment serves errors", ("release_errors",),
                        "kubectl --context kind-oncall -n oncall rollout undo deployment/shop"),
    "slow-query": Cause("Slow database query", ("slow_queries",),
                        "./faultctl clear"),
    "db-leak": Cause("Database connections exhausted", ("pool_full",),
                     "./faultctl clear"),
    "oom": Cause("Shop container exceeded its memory limit", ("oom_killed",),
                 "./faultctl clear"),
    "crash-loop": Cause("Shop startup configuration is invalid", ("bad_config",),
                        "./faultctl clear"),
    "redis-down": Cause("Redis unavailable", ("redis_errors",),
                        "kubectl --context kind-oncall -n oncall scale deployment/redis --replicas=1",
                        "kubectl --context kind-oncall -n oncall scale deployment/redis --replicas=0"),
    "dependency-timeout": Cause("Upstream dependency timed out", ("upstream_timeouts",),
                                "./faultctl clear"),
    "cpu-throttle": Cause("Shop container CPU throttled", ("cpu_throttling",),
                          "./faultctl clear"),
}


@dataclass(frozen=True)
class Evidence:
    source: str
    timestamp: str
    link: str
    signals: tuple[str, ...] = ()
    detail: str = ""
    error: bool = False
    restart_count: int | None = None
    exit_code: int | None = None
    termination_reason: str | None = None
    ready: bool | None = None


CONFIDENT_THRESHOLD = 0.80
SIGNAL_USES = Counter(signal for cause in CAUSES.values() for signal in cause.signals)


def event_time(value: str) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else None


@dataclass(frozen=True)
class Ranking:
    hypotheses: list[tuple[str, float]]
    recency_unverified: list[str]


def rank(evidence: list[Evidence]) -> Ranking:
    alert = next((item for item in evidence if item.source == "alertmanager" and not item.error),
                 None)
    reference = event_time(alert.timestamp) if alert else None
    ranked: list[tuple[str, float]] = []
    unverified: list[str] = []
    for key, cause in CAUSES.items():
        support: dict[str, tuple[float, bool]] = {}
        for item in evidence:
            if item.error or item.source == "alertmanager":
                continue
            matched = set(cause.signals).intersection(item.signals)
            if not matched:
                continue
            primary = any(SIGNAL_USES[signal] == 1 for signal in matched)
            # Prometheus records the instant query time, which is not the signal's event time.
            observed = event_time(item.timestamp) if item.source != "prometheus" else None
            penalty = 0.0
            verified = reference is not None and observed is not None
            if reference is not None and observed is not None:
                age = max(0.0, (reference - observed).total_seconds())
                penalty = 0.15 * min(1.0, age / 300)
            contribution = ((0.90 if primary else 0.65) - penalty, verified)
            support[item.source] = max(support.get(item.source, (0.0, False)), contribution)
        strongest = sorted(support.values(), reverse=True)[:2]
        if strongest:
            score = strongest[0][0]
            if len(strongest) == 2:
                score += 0.15 * strongest[1][0]
            ranked.append((key, round(min(0.98, score), 6)))
            if any(not verified for _, verified in strongest):
                unverified.append(key)

    # Equal scores stay equal. The cause ID only controls their display order.
    ranked.sort(key=lambda entry: (-entry[1], entry[0]))
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        ranked = [(key, round(max(0.0, value - 0.15), 6)) for key, value in ranked]
    return Ranking(ranked, unverified)
