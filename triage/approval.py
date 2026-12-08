"""Persistence and resume operations for the single-instance demo."""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from fcntl import LOCK_EX, flock
from pathlib import Path
from typing import Any, cast

from triage.domain import Evidence
from triage.engine import Decision, State, build_graph


@contextmanager
def incident_graph(folder: Path, incident: str, collect: Callable[[], list[Evidence]], mode: str
                   ) -> Iterator[Any]:
    from langgraph.checkpoint.sqlite import SqliteSaver

    folder.mkdir(parents=True, exist_ok=True)
    # Serialize checkpoint transitions and report publication across local workers.
    with (folder / f"{incident}.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        with closing(sqlite3.connect(folder / "checkpoints.sqlite", check_same_thread=False)) as db:
            yield build_graph(collect, mode, incident, SqliteSaver(db))


def thread(incident: str) -> dict[str, dict[str, str]]:
    return {"configurable": {"thread_id": incident}}


def start(graph: Any, state: State) -> State:
    config = thread(state["incident"])
    state = {"tool_calls": 0, "alert_name": "", **state}
    snapshot = graph.get_state(config)
    if snapshot.interrupts or (snapshot.values and not snapshot.next):
        return cast(State, snapshot.values)
    return cast(State, graph.invoke(None if snapshot.values else state, config))


def resume(graph: Any, incident: str, decision: Decision) -> State:
    from langgraph.types import Command

    config = thread(incident)
    snapshot = graph.get_state(config)
    if not snapshot.values:
        raise KeyError(incident)
    if snapshot.interrupts:
        return cast(State, graph.invoke(Command(resume=decision), config))
    existing = snapshot.values.get("decision")
    if existing and all(existing[key] == decision[key] for key in ("action", "approver")):
        # A retry can repair a report write after the checkpoint already committed.
        return cast(State, snapshot.values if not snapshot.next else graph.invoke(None, config))
    raise ValueError("Incident is not awaiting approval")
