"""
backend/routes/health.py
------------------------

Liveness endpoint:
GET /healthz answers "is the process up and serving HTTP?". It is public,
touches no database or other dependency, and returns no configuration or
secrets, so container and CI health checks can call it at any time.

Dependency readiness (database connectivity) is a separate concern and gets
its own endpoint in a later stage, so a database outage never makes a
healthy process look dead.
"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Body returned by GET /healthz."""

    status: Literal["ok"]


@router.get("/healthz", summary="Process liveness check")
def get_health() -> HealthResponse:
    """Return {"status": "ok"} whenever the process can serve requests."""
    return HealthResponse(status="ok")
