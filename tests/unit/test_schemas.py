"""
tests/unit/test_schemas.py
--------------------------

UserCreate input contract, without HTTP or a database: trimming and
normalization, strict types, limits, unknown fields, and that validation
messages never contain the rejected value.
"""

from typing import Any

import pytest
from pydantic import ValidationError

from backend.models import MAX_AGE, MAX_NAME_LENGTH
from backend.schemas import UserCreate

VALID = {"name": "Avery Brooks", "age": 31, "birth_state": "AZ"}


def _with(**changes: Any) -> dict[str, Any]:
    """helper: a valid payload with some fields replaced."""
    return {**VALID, **changes}


def _error_locations(payload: dict[str, Any]) -> list[tuple[str | int, ...]]:
    """helper: validate the payload and return the locations of every error."""
    with pytest.raises(ValidationError) as error:
        UserCreate.model_validate(payload)
    return [issue["loc"] for issue in error.value.errors()]


def test_valid_payload_is_accepted_unchanged() -> None:
    """Guards the happy path: a clean payload passes through as-is."""
    user = UserCreate.model_validate(VALID)

    assert user.model_dump() == VALID


def test_name_and_state_are_normalized() -> None:
    """Guards that names are trimmed and states trimmed and upper-cased before storage."""
    user = UserCreate.model_validate(_with(name="  Avery Brooks  ", birth_state=" az "))

    assert user.name == "Avery Brooks"
    assert user.birth_state == "AZ"


@pytest.mark.parametrize("age", [0, MAX_AGE], ids=["minimum", "maximum"])
def test_age_boundaries_are_accepted(age: int) -> None:
    """Boundary: the youngest and oldest allowed ages are valid."""
    assert UserCreate.model_validate(_with(age=age)).age == age


def test_name_at_maximum_length_is_accepted() -> None:
    """Boundary: a name exactly at the length limit is valid."""
    name = "a" * MAX_NAME_LENGTH

    assert UserCreate.model_validate(_with(name=name)).name == name


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", ""),
        ("name", "   "),
        ("name", "a" * (MAX_NAME_LENGTH + 1)),
        ("name", 123),
        ("age", -1),
        ("age", MAX_AGE + 1),
        ("age", "31"),
        ("age", 31.0),
        ("age", True),
        ("age", None),
        ("birth_state", "ZZ"),
        ("birth_state", "DC"),
        ("birth_state", "Arizona"),
        ("birth_state", ""),
        ("birth_state", 12),
    ],
    ids=[
        "name-empty",
        "name-blank",
        "name-too-long",
        "name-not-string",
        "age-negative",
        "age-too-old",
        "age-string",
        "age-float",
        "age-boolean",
        "age-null",
        "state-unknown",
        "state-not-a-state",
        "state-full-name",
        "state-empty",
        "state-not-string",
    ],
)
def test_invalid_field_is_rejected_at_its_location(field: str, value: Any) -> None:
    """Guards each validation rule and that the error points at the offending field."""
    assert _error_locations(_with(**{field: value})) == [(field,)]


@pytest.mark.parametrize("missing", ["name", "age", "birth_state"])
def test_missing_field_is_rejected(missing: str) -> None:
    """Guards that every writable field is required."""
    payload = {key: value for key, value in VALID.items() if key != missing}

    assert _error_locations(payload) == [(missing,)]


@pytest.mark.parametrize("extra", ["id", "email"])
def test_unknown_field_is_rejected(extra: str) -> None:
    """Guards that clients cannot set the ID or smuggle in unexpected attributes."""
    assert _error_locations(_with(**{extra: 5})) == [(extra,)]


def test_validation_messages_do_not_echo_input() -> None:
    """Guards that error messages describe the rule, never the submitted value."""
    with pytest.raises(ValidationError) as error:
        UserCreate.model_validate(_with(birth_state="Secretville", age="sixty"))

    messages = " ".join(issue["msg"] for issue in error.value.errors())
    assert "Secretville" not in messages
    assert "sixty" not in messages
