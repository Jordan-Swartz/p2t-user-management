"""
backend/routes/users.py
-----------------------

HTTP layer for /api/users. Thin by design: FastAPI validates the path and body
(backend/schemas.py), the user service does the work and owns the transaction
(backend/services/user_service.py), and errors are mapped centrally
(backend/errors.py, backend/middleware.py).

Endpoints in this stage (pre-authentication, local development only):
  POST /api/users        201 + Location header + created record
  GET  /api/users/{id}   200 + record, or 404

Endpoints are plain `def`: SQLAlchemy here is synchronous, so FastAPI runs
them in its threadpool instead of blocking the event loop.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response, status
from sqlalchemy.orm import Session

from backend.db import get_session
from backend.errors import ErrorResponse, ValidationErrorResponse
from backend.schemas import UserCreate, UserRead
from backend.services import user_service

router = APIRouter(prefix="/api/users", tags=["users"])

# Largest value of PostgreSQL's 4-byte INTEGER (the users.id column); larger
# IDs cannot exist, so reject them as invalid input rather than query for them.
MAX_USER_ID = 2_147_483_647

UserId = Annotated[
    int,
    Path(gt=0, le=MAX_USER_ID, description="Positive integer user ID", examples=[1]),
]
SessionDep = Annotated[Session, Depends(get_session)]

# shared OpenAPI documentation for the error bodies these routes can return
VALIDATION_ERROR = {status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ValidationErrorResponse}}
NOT_FOUND = {status.HTTP_404_NOT_FOUND: {"model": ErrorResponse}}
SERVER_ERROR = {status.HTTP_500_INTERNAL_SERVER_ERROR: {"model": ErrorResponse}}


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a user",
    responses={**VALIDATION_ERROR, **SERVER_ERROR},
)
def create_user(payload: UserCreate, session: SessionDep, response: Response) -> UserRead:
    """Create a user record and point the Location header at it."""
    user = user_service.create_user(session, payload)
    response.headers["Location"] = f"{router.prefix}/{user.id}"
    return UserRead.model_validate(user)


@router.get(
    "/{user_id}",
    summary="Retrieve a user by ID",
    responses={**NOT_FOUND, **VALIDATION_ERROR, **SERVER_ERROR},
)
def get_user(user_id: UserId, session: SessionDep) -> UserRead:
    """Return one user record, or 404 if the ID does not exist."""
    return UserRead.model_validate(user_service.get_user(session, user_id))
