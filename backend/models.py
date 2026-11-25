"""
backend/models.py
-----------------

SQLAlchemy ORM model for the `users` table.

Used by the user service (backend/services/user_service.py) for reads and
writes, and by Alembic as the target metadata. The schema itself is created
only by migrations (migrations/versions/); the app never calls create_all().

Constraints live in the database as well as in the request schemas, so a bad
row cannot be written even by a code path that skips API validation:
  - id:          database-generated identity, always positive
  - name:        1-120 characters, not blank
  - age:         integer 0-130
  - birth_state: one of the 50 U.S. state abbreviations, upper case
"""

from sqlalchemy import CheckConstraint, Identity, Integer, MetaData, SmallInteger, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from backend.us_states import US_STATE_CODES

# Limits shared with the request schemas (backend/schemas.py).
MAX_NAME_LENGTH = 120
MIN_AGE = 0
MAX_AGE = 130
STATE_CODE_LENGTH = 2

# Deterministic constraint/index names, so migrations and error handling can
# refer to them and autogenerate does not invent random names.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "pk": "pk_%(table_name)s",
}


def _state_codes_sql() -> str:
    """helper: render the state list as a sorted SQL IN-list for the CHECK constraint."""
    return ", ".join(f"'{code}'" for code in sorted(US_STATE_CODES))


class Base(DeclarativeBase):
    """Declarative base whose metadata Alembic compares against the database."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class User(Base):
    """One user record: generated ID, full name, age and U.S. birth state."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(f"char_length(btrim(name)) BETWEEN 1 AND {MAX_NAME_LENGTH}", name="name"),
        CheckConstraint(f"age BETWEEN {MIN_AGE} AND {MAX_AGE}", name="age"),
        CheckConstraint(f"birth_state IN ({_state_codes_sql()})", name="birth_state"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(MAX_NAME_LENGTH), nullable=False)
    age: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    # indexed for the birth_state filter on GET /api/users
    birth_state: Mapped[str] = mapped_column(String(STATE_CODE_LENGTH), nullable=False, index=True)

    def __repr__(self) -> str:
        """Identify the row by ID only, so personal data never lands in logs or tracebacks."""
        return f"User(id={self.id!r})"
