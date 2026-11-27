"""
backend/errors.py
-----------------

Application errors and the JSON error contract.

The service raises the domain errors defined here; register_error_handlers()
(called by create_app) maps them, and request validation failures, to safe
JSON responses. Unexpected exceptions are handled one layer further out, by
RequestContextMiddleware (backend/middleware.py), so they are logged once with
the request ID and never reach Uvicorn's own traceback logging.

Contract:
  422  {"detail": [{"loc": ["body", "age"], "msg": "...", "type": "..."}]}
       invalid body, path ID, birth_state filter or malformed JSON;
       locations and messages only, never the submitted values
  404  {"detail": "User not found"}   (GET/PUT/DELETE of a missing ID,
       including a repeated DELETE)
  500  {"detail": "Internal server error"}   (see backend/middleware.py)
"""

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel


class UserNotFoundError(Exception):
    """Raised by the user service when no record has the requested ID."""

    def __init__(self, user_id: int) -> None:
        """Keep the ID for diagnostics; it is not personal data."""
        super().__init__(f"user {user_id} not found")
        self.user_id = user_id


# --- Response bodies (documented in OpenAPI) -----------------------------------


class ErrorResponse(BaseModel):
    """Body of 404 and 500 responses."""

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


def register_error_handlers(app: FastAPI) -> None:
    """Attach the handlers above to the app."""
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(UserNotFoundError, handle_user_not_found)
