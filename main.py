"""Vercel entrypoint.

Vercel's Python runtime loads a top-level ``app`` from a supported entrypoint
file. The FastAPI application itself lives in ``triage/api.py``; this module
only re-exports it so the deployment picks it up without moving the app.
"""

from triage.api import app

__all__ = ["app"]
