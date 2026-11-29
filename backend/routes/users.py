"""
backend/routes/users.py
-----------------------

HTTP layer for /api/users. Thin by design: every route first requires an
Auth0 permission (backend/auth.py), FastAPI validates the path and body
(backend/schemas.py), the user service does the work and owns the transaction
(backend/services/user_service.py), and errors are mapped centrally
(backend/errors.py, backend/middleware.py).

Endpoints and the permission each requires:
  POST   /api/users                 write:users   201 + Location + created record
  GET    /api/users                 read:users    200 + array ordered by ID ([] when empty)
  GET    /api/users?birth_state=AZ  read:users    200 + only users born in that state
  GET    /api/users/{id}            read:users    200 + record, or 404
  PUT    /api/users/{id}            write:users   200 + replaced record (same ID), or 404
  DELETE /api/users/{id}            delete:users  204 + empty body, or 404 (also on repeat)

Viewer role = read:users; Administrator role = all three (set in Auth0).
No/invalid token is 401 and a valid token without the permission 403; the
permission dependency sits in each decorator's `dependencies`, so it runs
before the database session is opened. One exception to "auth first":
a body that is not valid JSON is rejected (422) while the request is read,
before any dependency runs; it never reaches the service.

Invalid bodies, IDs and filter values are 422; an unreachable database or
Auth0 key endpoint is 503 and any other unexpected failure 500
(see backend/errors.py).

Endpoints are plain `def`: SQLAlchemy here is synchronous, so FastAPI runs
them in its threadpool instead of blocking the event loop.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session

from backend.auth import DELETE_USERS, READ_USERS, WRITE_USERS, require_permission
from backend.db import get_session
from backend.errors import ErrorResponse, ValidationErrorResponse
from backend.schemas import StateCode, UserCreate, UserRead, UserUpdate
from backend.services import user_service

router = APIRouter(prefix="/api/users", tags=["users"])

# Largest value of PostgreSQL's 4-byte INTEGER (the users.id column); larger
# IDs cannot exist, so reject them as invalid input rather than query for them.
MAX_USER_ID = 2_147_483_647

UserId = Annotated[
    int,
    Path(gt=0, le=MAX_USER_ID, description="Positive integer user ID", examples=[1]),
]
BirthStateFilter = Annotated[
    StateCode | None,
    Query(description="Only users born in this state (trimmed, case-insensitive)"),
]
SessionDep = Annotated[Session, Depends(get_session)]

# one explicit permission check per route (see the table above)
CAN_READ = [Depends(require_permission(READ_USERS))]
CAN_WRITE = [Depends(require_permission(WRITE_USERS))]
CAN_DELETE = [Depends(require_permission(DELETE_USERS))]

# shared OpenAPI documentation for the error bodies these routes can return
VALIDATION_ERROR = {status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ValidationErrorResponse}}
ACCESS_ERROR = {
    status.HTTP_401_UNAUTHORIZED: {
        "model": ErrorResponse,
        "description": "Missing or invalid token",
    },
    status.HTTP_403_FORBIDDEN: {"model": ErrorResponse, "description": "Permission missing"},
}
NOT_FOUND = {status.HTTP_404_NOT_FOUND: {"model": ErrorResponse}}
# every route touches the database and may need Auth0's signing keys, so each
# can also answer 503 when either is unreachable
SERVER_ERROR = {
    status.HTTP_500_INTERNAL_SERVER_ERROR: {"model": ErrorResponse},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse},
}


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a user",
    dependencies=CAN_WRITE,
    responses={**ACCESS_ERROR, **VALIDATION_ERROR, **SERVER_ERROR},
)
def create_user(payload: UserCreate, session: SessionDep, response: Response) -> UserRead:
    """Create a user record and point the Location header at it."""
    user = user_service.create_user(session, payload)
    response.headers["Location"] = f"{router.prefix}/{user.id}"
    return UserRead.model_validate(user)


@router.get(
    "/{user_id}",
    summary="Retrieve a user by ID",
    dependencies=CAN_READ,
    responses={**ACCESS_ERROR, **NOT_FOUND, **VALIDATION_ERROR, **SERVER_ERROR},
)
def get_user(user_id: UserId, session: SessionDep) -> UserRead:
    """Return one user record, or 404 if the ID does not exist."""
    return UserRead.model_validate(user_service.get_user(session, user_id))


@router.get(
    "",
    summary="Retrieve all users, optionally filtered by birth state",
    dependencies=CAN_READ,
    responses={**ACCESS_ERROR, **VALIDATION_ERROR, **SERVER_ERROR},
)
def list_users(session: SessionDep, birth_state: BirthStateFilter = None) -> list[UserRead]:
    """Return users ordered by ID; birth_state narrows the list, no match gives []."""
    users = user_service.list_users(session, birth_state)
    return [UserRead.model_validate(user) for user in users]


@router.put(
    "/{user_id}",
    summary="Replace a user",
    dependencies=CAN_WRITE,
    responses={**ACCESS_ERROR, **NOT_FOUND, **VALIDATION_ERROR, **SERVER_ERROR},
)
def replace_user(user_id: UserId, payload: UserUpdate, session: SessionDep) -> UserRead:
    """Replace every writable field of an existing user; the ID stays the same."""
    return UserRead.model_validate(user_service.replace_user(session, user_id, payload))


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a user",
    dependencies=CAN_DELETE,
    responses={**ACCESS_ERROR, **NOT_FOUND, **VALIDATION_ERROR, **SERVER_ERROR},
)
def delete_user(user_id: UserId, session: SessionDep) -> Response:
    """Delete a user and return 204 with an empty body, or 404 if it does not exist."""
    user_service.delete_user(session, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
