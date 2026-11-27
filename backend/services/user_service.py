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

Flow (read one / list):
  user ID, or an optional normalized state code + Session
        |
        v   1. primary-key lookup, or SELECT ordered by ID (optionally
        |      filtered by birth_state); reads never commit
        |
        v   2. missing row -> UserNotFoundError (mapped to 404); an empty
        |      list is a normal result, not an error
  return the User / list of Users

Flow (replace / delete):
  user ID (+ validated UserUpdate) + Session
        |
        v   1. one UPDATE ... RETURNING / DELETE ... RETURNING by primary key,
        |      so "does it exist?" and the write are a single atomic statement
        |      (no read-then-write race with a concurrent delete)
        |
        v   2. no row returned -> UserNotFoundError (404); this also makes
        |      a repeated DELETE a 404
        |
        v   3. commit; on any failure (including 2) roll back and re-raise
  return the replaced User (same ID) / nothing

Lifecycle:
  backend.db.get_session creates and closes the Session; this module only
  decides when a write is committed or rolled back.

Logging: only user IDs and counts are logged; name, age and state are
personal data and never appear in log lines.
"""

import logging

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from backend.errors import UserNotFoundError
from backend.models import User
from backend.schemas import UserCreate, UserUpdate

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


def list_users(session: Session, birth_state: str | None = None) -> list[User]:
    """Return every user ordered by ID, optionally only those born in one state."""
    # 1. birth_state is already trimmed, upper-cased and validated by the schema;
    #    the column is indexed, and ORDER BY id keeps the output deterministic
    statement = select(User).order_by(User.id)
    if birth_state is not None:
        statement = statement.where(User.birth_state == birth_state)
    # 2. no match is simply []
    return list(session.scalars(statement))


def replace_user(session: Session, user_id: int, data: UserUpdate) -> User:
    """Overwrite every writable field of an existing user; the ID never changes."""
    # 1. atomic existence check + write; RETURNING gives back the stored row
    statement = (
        update(User)
        .where(User.id == user_id)
        .values(name=data.name, age=data.age, birth_state=data.birth_state)
        .returning(User)
    )
    try:
        user = session.scalars(statement).one_or_none()
        # 2. nothing matched: undo the (empty) transaction and report 404
        if user is None:
            raise UserNotFoundError(user_id)
        # 3.
        session.commit()
    except Exception:
        session.rollback()
        raise
    logger.info("user replaced", extra={"fields": {"user_id": user_id}})
    return user


def delete_user(session: Session, user_id: int) -> None:
    """Delete a user; raises UserNotFoundError if it does not exist (or is already gone)."""
    # 1.
    statement = delete(User).where(User.id == user_id).returning(User.id)
    try:
        deleted_id = session.scalars(statement).one_or_none()
        # 2. nothing matched (never existed, or already deleted)
        if deleted_id is None:
            raise UserNotFoundError(user_id)
        # 3.
        session.commit()
    except Exception:
        session.rollback()
        raise
    logger.info("user deleted", extra={"fields": {"user_id": user_id}})
