"""
tests/unit/test_models.py
-------------------------

Schema definition checks that need no database: the ORM model, the shared
state list and the frozen copy in the initial migration stay in agreement.
The real table is exercised against PostgreSQL in tests/integration/.
"""

import importlib.util
from pathlib import Path

from backend.models import MAX_NAME_LENGTH, User
from backend.us_states import US_STATE_CODES

MIGRATION_PATH = (
    Path(__file__).parents[2] / "migrations" / "versions" / "0001_create_users_table.py"
)


def _load_initial_migration():
    """helper: import the initial migration file as a module (it is not a package)."""
    spec = importlib.util.spec_from_file_location("initial_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_state_list_has_exactly_fifty_upper_case_codes() -> None:
    """Guards the accepted-state list: 50 two-letter, upper-case abbreviations."""
    assert len(US_STATE_CODES) == 50
    assert all(len(code) == 2 and code.isupper() for code in US_STATE_CODES)
    assert "DC" not in US_STATE_CODES and "PR" not in US_STATE_CODES


def test_migration_state_list_matches_application_list() -> None:
    """Guards that the database CHECK and API validation accept the same states."""
    migration = _load_initial_migration()

    assert set(migration.STATE_CODES) == US_STATE_CODES
    assert len(migration.STATE_CODES) == len(US_STATE_CODES)


def test_user_columns_are_required() -> None:
    """Guards that every stored attribute is NOT NULL, matching the API contract."""
    columns = User.__table__.columns

    assert {column.name for column in columns} == {"id", "name", "age", "birth_state"}
    assert not any(column.nullable for column in columns)
    assert columns["name"].type.length == MAX_NAME_LENGTH


def test_user_id_is_database_generated() -> None:
    """Guards that IDs come from a GENERATED ALWAYS identity, never from clients."""
    identity = User.__table__.columns["id"].identity

    assert identity is not None and identity.always is True


def test_user_repr_omits_personal_data() -> None:
    """Guards that logging or a traceback of a User shows only its ID."""
    user = User(id=7, name="Avery Brooks", age=31, birth_state="AZ")

    assert repr(user) == "User(id=7)"
