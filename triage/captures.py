"""JSON evidence bundles for the live evaluation and offline replay."""

import json
import tempfile
from pathlib import Path
from typing import Any

from triage.domain import CAUSES, Evidence


def write_capture(path: Path, content: dict[str, Any], *, overwrite: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(content, handle, indent=2)
            handle.write("\n")
            handle.close()
            if overwrite:
                temporary.replace(path)
            else:
                path.hardlink_to(temporary)
        finally:
            temporary.unlink(missing_ok=True)


def captured_evidence(payload: dict[str, Any]) -> list[Evidence]:
    records = payload["evidence"]
    if not isinstance(records, list):
        raise TypeError("evidence must be a list")
    entries = []
    for item in records:
        if not isinstance(item, dict):
            raise TypeError("evidence entries must be objects")
        for field in ("source", "timestamp", "link", "detail"):
            if not isinstance(item[field], str):
                raise TypeError(f"evidence {field} must be a string")
        signals = item["signals"]
        if not isinstance(signals, list) or any(not isinstance(signal, str) for signal in signals):
            raise TypeError("evidence signals must be a list of strings")
        if not isinstance(item["error"], bool):
            raise TypeError("evidence error must be a boolean")
        for field, kind in (("restart_count", int), ("exit_code", int),
                            ("termination_reason", str), ("ready", bool)):
            if item.get(field) is not None and type(item[field]) is not kind:
                raise TypeError(f"invalid evidence {field}")
        entries.append(Evidence(item["source"], item["timestamp"], item["link"],
                                tuple(signals), item["detail"], item["error"],
                                item.get("restart_count"), item.get("exit_code"),
                                item.get("termination_reason"), item.get("ready")))
    return entries


def load_capture(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text())
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ValueError("expected a version 1 capture object")
        expected = payload["expected"]
        if not isinstance(expected, str) or expected not in CAUSES:
            raise ValueError("unknown expected cause")
        if expected != path.stem or payload.get("id") != path.stem:
            raise ValueError("capture ID and expected cause must match its filename")
        alert = payload["alert"]
        if not isinstance(alert, dict) or not isinstance(alert.get("startsAt"), str):
            raise TypeError("capture needs an alert with a startsAt timestamp")
        for field in ("report_path", "recorded_at"):
            if not isinstance(payload[field], str) or not payload[field]:
                raise ValueError(f"capture needs {field}")
        records = captured_evidence(payload)
        if not any(item.source == "alertmanager" and item.timestamp == alert["startsAt"]
                   for item in records):
            raise ValueError("evidence must include the captured alert")
        return payload
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
