"""
backend/routes/health.py
------------------------

Health endpoints, both public, minimal and free of configuration or secrets:

  GET /healthz  liveness: "is the process up and serving HTTP?" Touches no
                database or other dependency, so a database outage never makes
                a healthy process look dead (container health checks use it).
  GET /readyz   readiness: "can this instance serve user requests right now?"
                Runs a bounded SELECT 1; 200 when the database answers, 503
                when it does not. Bounded by the engine's connect, statement
                and pool timeouts (backend/db.py), so it cannot hang.
"""

import logging
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from backend.db import check_database_connection
from backend.logging_config import describe_exception

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Body returned by GET /healthz."""

    status: Literal["ok"]


class ReadinessResponse(BaseModel):
    """Body returned by GET /readyz."""

    status: Literal["ok", "unavailable"]


@router.get("/healthz", summary="Process liveness check")
def get_health() -> HealthResponse:
    """Return {"status": "ok"} whenever the process can serve requests."""
    return HealthResponse(status="ok")


@router.get(
    "/readyz",
    summary="Database readiness check",
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
def get_readiness(request: Request, response: Response) -> ReadinessResponse:
    """Return 200 if the database answers a trivial query in time, otherwise 503."""
    try:
        check_database_connection(request.app.state.engine)
    except SQLAlchemyError as exc:
        # type and location only: driver messages name hosts, users and databases
        logger.warning("readiness check failed", extra={"fields": describe_exception(exc)})
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(status="unavailable")
    return ReadinessResponse(status="ok")
