"""Create the users table.

Revision ID: 0001
Revises:
Create Date: 2026-11-25

Initial schema: one `users` table with a database-generated identity ID and
CHECK constraints matching the API contract (see backend/models.py).

The state list is frozen here on purpose: a migration must produce the same
schema forever, even if backend/us_states.py changes later. A unit test checks
that this copy and the application's list agree.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# frozen copy of the 50 U.S. state abbreviations at the time of this revision
STATE_CODES = (
    "AK", "AL", "AR", "AZ", "CA", "CO", "CT", "DE", "FL", "GA",
    "HI", "IA", "ID", "IL", "IN", "KS", "KY", "LA", "MA", "MD",
    "ME", "MI", "MN", "MO", "MS", "MT", "NC", "ND", "NE", "NH",
    "NJ", "NM", "NV", "NY", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VA", "VT", "WA", "WI", "WV", "WY",
)  # fmt: skip


def upgrade() -> None:
    """Create the users table, its CHECK constraints and the birth_state index."""
    state_list = ", ".join(f"'{code}'" for code in STATE_CODES)
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("age", sa.SmallInteger(), nullable=False),
        sa.Column("birth_state", sa.String(length=2), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.CheckConstraint(
            "char_length(btrim(name)) BETWEEN 1 AND 120", name=op.f("ck_users_name")
        ),
        sa.CheckConstraint("age BETWEEN 0 AND 130", name=op.f("ck_users_age")),
        sa.CheckConstraint(f"birth_state IN ({state_list})", name=op.f("ck_users_birth_state")),
    )
    op.create_index(op.f("ix_users_birth_state"), "users", ["birth_state"])


def downgrade() -> None:
    """Drop the users table (and with it every record)."""
    op.drop_index(op.f("ix_users_birth_state"), table_name="users")
    op.drop_table("users")
