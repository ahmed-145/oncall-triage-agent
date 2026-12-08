"""Serialize report literals and read the machine-readable report footer."""

import json
from typing import Any

FOOTER_PREFIX = "<!-- triage-eval "
FOOTER_SUFFIX = " -->"


def literal(value: object) -> str:
    return json.dumps(value, ensure_ascii=True).replace("<", r"\u003c").replace(
        ">", r"\u003e").replace("`", r"\u0060")


def parse_report_metadata(document: str) -> dict[str, Any]:
    lines = document.rstrip().splitlines()
    candidates = [line for line in lines if line.startswith("<!-- triage-eval")]
    if len(candidates) != 1 or candidates[0] != lines[-1]:
        raise ValueError("expected exactly one triage-eval footer at the end of the report")
    footer = candidates[0]
    if not footer.startswith(FOOTER_PREFIX) or not footer.endswith(FOOTER_SUFFIX):
        raise ValueError("malformed triage-eval footer")
    payload = footer[len(FOOTER_PREFIX):-len(FOOTER_SUFFIX)]
    if "<!--" in payload or "-->" in payload or any(not char.isprintable() for char in payload):
        raise ValueError("unescaped delimiter or control character in triage-eval footer")
    try:
        metadata = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ValueError("invalid JSON in triage-eval footer") from exc
    if not isinstance(metadata, dict):
        raise TypeError("triage-eval footer must contain a JSON object")
    return metadata
