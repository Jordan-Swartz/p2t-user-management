"""
backend/services/user_service.py
--------------------------------

User record operations:
Called by the routes in backend/routes/users.py with validated input and the
request's Session; owns the database transaction boundary, not HTTP details.

Flow (create):
  validated UserCreate + request-scoped Session
        |
        v   1. build the ORM object and add it to the session
        |
        v   2. commit; on any failure roll back and re-raise, so the request's
        |      session is clean and the error reaches the safe 500 handler
  return the committed User (ID assigned by the database)

Flow (read):
  user ID + Session
        |
        v   1. primary-key lookup (no write, so no commit)
        |
        v   2. missing row -> UserNotFoundError (mapped to 404)
  return the User

Lifecycle:
  backend.db.get_session creates and closes the Session; this module only
  decides when a write is committed or rolled back.
"""

import logging

from sqlalchemy.orm import Session

from backend.errors import UserNotFoundError
from backend.models import User
from backend.schemas import UserCreate

logger = logging.getLogger(__name__)


def create_user(session: Session, data: UserCreate) -> User:
    """Insert a new user record and commit it; returns the stored row with its new ID."""
    # 1.
    user = User(name=data.name, age=data.age, birth_state=data.birth_state)
    session.add(user)
    # 2. explicit transaction boundary for the write
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise
    # log the ID only: name, age and state are personal data
    logger.info("user created", extra={"fields": {"user_id": user.id}})
    return user


def get_user(session: Session, user_id: int) -> User:
    """Return the user with this ID, or raise UserNotFoundError."""
    # 1.
    user = session.get(User, user_id)
    # 2.
    if user is None:
        raise UserNotFoundError(user_id)
    return user
