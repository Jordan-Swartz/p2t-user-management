"""
backend/schemas.py
------------------

Request and response bodies for /api/users (Pydantic v2).

Routes (backend/routes/users.py) use these to validate input and shape output;
the service receives an already-validated UserCreate or UserUpdate.

Input contract (UserCreate for POST, UserUpdate for PUT; identical rules,
because PUT is a full replacement):
  - exactly name, age, birth_state; unknown keys (including "id") are rejected
  - name:        trimmed, then 1-120 characters
  - age:         a JSON integer 0-130; strings, booleans and floats are rejected
                 (strict mode), so "31", true and 31.0 all fail
  - birth_state: trimmed and upper-cased, then must be one of the 50 U.S.
                 state abbreviations ("az " -> "AZ")

The `birth_state` list filter (GET /api/users?birth_state=az) reuses
StateCode, so it is normalized and validated exactly like the body field.

Validation messages never include the submitted value; see backend/errors.py
for how they are turned into the 422 response.
"""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictInt, StringConstraints

from backend.models import MAX_AGE, MAX_NAME_LENGTH, MIN_AGE
from backend.us_states import US_STATE_CODES


def normalize_state_code(value: str) -> str:
    """Trim and upper-case a state abbreviation, then require one of the 50 states."""
    code = value.strip().upper()
    if code not in US_STATE_CODES:
        # fixed message: the rejected input is never echoed back
        raise ValueError("must be a two-letter U.S. state abbreviation, e.g. AZ")
    return code


# --- Reusable field types ----------------------------------------------------

UserName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_LENGTH),
    Field(description="Full name; surrounding whitespace is trimmed", examples=["Avery Brooks"]),
]
UserAge = Annotated[
    StrictInt,
    Field(ge=MIN_AGE, le=MAX_AGE, description="Age in whole years", examples=[31]),
]
StateCode = Annotated[
    str,
    AfterValidator(normalize_state_code),
    Field(description="U.S. state of birth (two-letter abbreviation)", examples=["AZ"]),
]


# --- Bodies --------------------------------------------------------------------


class UserCreate(BaseModel):
    """Body of POST /api/users: every writable field, nothing else."""

    model_config = ConfigDict(extra="forbid", strict=True)

    name: UserName
    age: UserAge
    birth_state: StateCode


class UserUpdate(UserCreate):
    """Body of PUT /api/users/{id}: a full replacement, so every field is required."""


class UserRead(BaseModel):
    """A stored user record as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int = Field(description="Database-generated identifier", examples=[1])
    name: str = Field(examples=["Avery Brooks"])
    age: int = Field(examples=[31])
    birth_state: str = Field(examples=["AZ"])
