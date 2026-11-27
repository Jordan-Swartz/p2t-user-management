"""
backend/errors.py
-----------------

Application errors and the JSON error contract.

The service raises the domain errors defined here; register_error_handlers()
(called by create_app) maps them, and request validation failures, to safe
JSON responses. Exceptions that escape a route are handled one layer further
out, by RequestContextMiddleware (backend/middleware.py), so they are logged
once with the request ID and never reach Uvicorn's own traceback logging; it
uses is_database_unavailable() below to choose between 503 and 500.

Contract:
  422  {"detail": [{"loc": ["body", "age"], "msg": "...", "type": "..."}]}
       invalid body, path ID, birth_state filter or malformed JSON;
       locations and messages only, never the submitted values
  401  {"detail": "Not authenticated"}      no bearer access token
       {"detail": "Invalid access token"}   bad signature, issuer, audience,
       algorithm, expiry, claims or unknown signing key (backend/auth.py);
       both carry a WWW-Authenticate: Bearer header (RFC 6750)
  403  {"detail": "Insufficient permissions"}   valid token without the
       permission the route requires
  404  {"detail": "User not found"}   (GET/PUT/DELETE of a missing ID,
       including a repeated DELETE)
  503  {"detail": "Service temporarily unavailable"}
       the database could not be reached or dropped the connection
       (see is_database_unavailable), or Auth0's signing keys could not be
       fetched and no usable cached key exists; the request is never
       authorized in that case, and retrying later may succeed
  500  {"detail": "Internal server error"}   any other unexpected failure,
       including other database errors (see backend/middleware.py)
"""

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

logger = logging.getLogger(__name__)

# shared with backend/middleware.py's database 503, so both outages look alike
SERVICE_UNAVAILABLE_DETAIL = "Service temporarily unavailable"

# --- Database availability -----------------------------------------------------

# PostgreSQL SQLSTATEs that mean "the server is not available", not "this
# statement is wrong": class 08 (connection exception) and the 57P0x
# shutdown/start-up states. Other OperationalErrors, such as a statement
# timeout (57014) or a deadlock (40P01), stay generic 500s.
CONNECTION_EXCEPTION_CLASS = "08"
SERVER_UNAVAILABLE_SQLSTATES = frozenset({"57P01", "57P02", "57P03"})


def is_database_unavailable(exc: BaseException) -> bool:
    """Return True only for failures that mean the database cannot be reached right now."""
    # no pooled connection became free within POOL_TIMEOUT_SECONDS (backend/db.py)
    if isinstance(exc, PoolTimeoutError):
        return True
    if not isinstance(exc, DBAPIError):
        return False
    # SQLAlchemy recognized a lost connection (server closed it, network reset)
    if exc.connection_invalidated:
        return True
    if not isinstance(exc, OperationalError):
        return False
    sqlstate = getattr(exc.orig, "sqlstate", None)
    # libpq-level failures (refused, unreachable host, connect timeout) carry
    # no SQLSTATE at all: the server never answered
    if sqlstate is None:
        return True
    return (
        sqlstate.startswith(CONNECTION_EXCEPTION_CLASS) or sqlstate in SERVER_UNAVAILABLE_SQLSTATES
    )


class UserNotFoundError(Exception):
    """Raised by the user service when no record has the requested ID."""

    def __init__(self, user_id: int) -> None:
        """Keep the ID for diagnostics; it is not personal data."""
        super().__init__(f"user {user_id} not found")
        self.user_id = user_id


# --- Access errors (raised by backend/auth.py) ----------------------------------


class AuthenticationError(Exception):
    """No usable access token: answered with 401."""

    def __init__(self, reason: str, *, missing: bool = False) -> None:
        """reason: short safe code for the log (never token content); missing: no token sent."""
        super().__init__(reason)
        self.reason = reason
        self.missing = missing


class PermissionDeniedError(Exception):
    """Valid token that lacks the permission a route requires: answered with 403."""

    def __init__(self, permission: str) -> None:
        """Keep the required permission name for the log; it is not secret."""
        super().__init__(f"missing permission {permission}")
        self.permission = permission


class SigningKeysUnavailableError(Exception):
    """Auth0 signing keys could not be fetched and none is cached: answered with 503."""


# --- Response bodies (documented in OpenAPI) -----------------------------------


class ErrorResponse(BaseModel):
    """Body of 401, 403, 404, 500 and 503 responses."""

    detail: str


class ValidationIssue(BaseModel):
    """One invalid input: where it is, what is wrong, and a stable error type."""

    loc: list[str | int]
    msg: str
    type: str


class ValidationErrorResponse(BaseModel):
    """Body of 422 responses."""

    detail: list[ValidationIssue]


# --- Handlers ------------------------------------------------------------------


def safe_validation_issues(exc: RequestValidationError) -> list[dict[str, object]]:
    """Keep only loc, msg and type from each error; drop the echoed input and context."""
    return [
        {"loc": list(error["loc"]), "msg": error["msg"], "type": error["type"]}
        for error in exc.errors()
    ]


async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """Return 422 with field locations but none of the submitted values."""
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": safe_validation_issues(exc)},
    )


async def handle_user_not_found(_request: Request, _exc: UserNotFoundError) -> JSONResponse:
    """Return the generic 404 body for a missing user record."""
    return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": "User not found"})


async def handle_authentication_error(_request: Request, exc: AuthenticationError) -> JSONResponse:
    """Return 401 with an RFC 6750 challenge; log only the safe reason code."""
    logger.info("access token rejected", extra={"fields": {"reason": exc.reason}})
    if exc.missing:
        detail, challenge = "Not authenticated", "Bearer"
    else:
        detail, challenge = "Invalid access token", 'Bearer error="invalid_token"'
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"detail": detail},
        headers={"WWW-Authenticate": challenge},
    )


async def handle_permission_denied(_request: Request, exc: PermissionDeniedError) -> JSONResponse:
    """Return 403 for an authenticated caller without the required permission."""
    logger.info("permission denied", extra={"fields": {"required": exc.permission}})
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={"detail": "Insufficient permissions"},
        headers={"WWW-Authenticate": 'Bearer error="insufficient_scope"'},
    )


async def handle_signing_keys_unavailable(
    _request: Request, _exc: SigningKeysUnavailableError
) -> JSONResponse:
    """Return a generic 503 when the token cannot be checked; never authorize instead."""
    # an expected outage, not a bug: no traceback; the failed fetch itself is
    # logged once by JwksKeyResolver ("jwks fetch failed", exception type only)
    logger.warning("auth signing keys unavailable")
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": SERVICE_UNAVAILABLE_DETAIL},
    )


def register_error_handlers(app: FastAPI) -> None:
    """Attach the handlers above to the app."""
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(UserNotFoundError, handle_user_not_found)
    app.add_exception_handler(AuthenticationError, handle_authentication_error)
    app.add_exception_handler(PermissionDeniedError, handle_permission_denied)
    app.add_exception_handler(SigningKeysUnavailableError, handle_signing_keys_unavailable)
