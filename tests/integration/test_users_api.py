"""
tests/integration/test_users_api.py
-----------------------------------

POST /api/users and GET /api/users/{id} against real PostgreSQL through the
FastAPI TestClient: create/read, normalization, validation, missing records,
readiness, database constraints, transaction rollback and connection cleanup.
"""

from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.schemas import UserCreate
from backend.services import user_service

pytestmark = pytest.mark.integration

AVERY = {"name": "Avery Brooks", "age": 31, "birth_state": "AZ"}


def _stored_rows(engine: Engine) -> list[dict[str, Any]]:
    """helper: read the users table directly, bypassing the API."""
    with engine.connect() as connection:
        result = connection.execute(
            text("SELECT id, name, age, birth_state FROM users ORDER BY id")
        )
        return [dict(row) for row in result.mappings()]


def created_location(user_id: int) -> str:
    """helper: the URL a created user is served from."""
    return f"/api/users/{user_id}"


# --- create and read ---------------------------------------------------------------


def test_create_returns_201_with_location_and_record(client: TestClient) -> None:
    """Guards the POST contract: 201, Location header and the stored record."""
    response = client.post("/api/users", json=AVERY)

    assert response.status_code == 201
    body = response.json()
    assert body == {"id": body["id"], **AVERY}
    assert body["id"] > 0
    assert response.headers["Location"] == f"/api/users/{body['id']}"


def test_created_user_is_persisted_and_fetchable(client: TestClient, engine: Engine) -> None:
    """Guards that a created record is really in PostgreSQL and GET returns it unchanged."""
    created = client.post("/api/users", json=AVERY).json()

    fetched = client.get(created_location(created["id"]))

    assert fetched.status_code == 200
    assert fetched.json() == created
    assert _stored_rows(engine) == [created]


def test_input_is_normalized_before_storage(client: TestClient, engine: Engine) -> None:
    """Guards that trimming and state upper-casing happen before the row is written."""
    response = client.post(
        "/api/users", json={"name": "  Jordan Lee  ", "age": 0, "birth_state": " tx "}
    )

    assert response.status_code == 201
    assert _stored_rows(engine) == [
        {"id": response.json()["id"], "name": "Jordan Lee", "age": 0, "birth_state": "TX"}
    ]


def test_each_record_gets_a_distinct_generated_id(client: TestClient) -> None:
    """Guards that the database, not the client, assigns unique increasing IDs."""
    ids = [client.post("/api/users", json=AVERY).json()["id"] for _ in range(3)]

    assert len(set(ids)) == 3
    assert ids == sorted(ids)


# --- invalid input and missing records ----------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {**AVERY, "name": "   "},
        {**AVERY, "age": 131},
        {**AVERY, "age": "31"},
        {**AVERY, "age": 31.5},
        {**AVERY, "birth_state": "ZZ"},
        {**AVERY, "id": 99},
        {"name": "Avery Brooks", "age": 31},
    ],
    ids=["blank-name", "age-too-old", "age-string", "age-float", "bad-state", "id-set", "missing"],
)
def test_invalid_payload_is_rejected_and_nothing_is_stored(
    client: TestClient, engine: Engine, payload: dict[str, Any]
) -> None:
    """Guards that invalid input gets 422 and never reaches the database."""
    response = client.post("/api/users", json=payload)

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][0] == "body"
    assert _stored_rows(engine) == []


def test_malformed_json_is_rejected(client: TestClient, engine: Engine) -> None:
    """Guards that a broken JSON body is a 422, not a 500, and stores nothing."""
    response = client.post(
        "/api/users", content='{"name": "Avery"', headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert _stored_rows(engine) == []


def test_missing_user_returns_404(client: TestClient) -> None:
    """Guards the not-found contract against a real, empty table."""
    response = client.get("/api/users/1")

    assert response.status_code == 404
    assert response.json() == {"detail": "User not found"}


@pytest.mark.parametrize("bad_id", ["0", "-5", "abc", "99999999999"])
def test_invalid_id_returns_422(client: TestClient, bad_id: str) -> None:
    """Guards that malformed or out-of-range IDs are rejected before any query."""
    response = client.get(f"/api/users/{bad_id}")

    assert response.status_code == 422


# --- readiness, schema and transactions --------------------------------------------


def test_readyz_is_ok_when_database_is_reachable(client: TestClient) -> None:
    """Guards the readiness success path against a live database."""
    response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(
    "values",
    [
        "('  ', 30, 'AZ')",
        "('Avery', 131, 'AZ')",
        "('Avery', -1, 'AZ')",
        "('Avery', 30, 'DC')",
        "('Avery', 30, 'az')",
        "(NULL, 30, 'AZ')",
    ],
    ids=["blank-name", "age-high", "age-negative", "not-a-state", "lower-case-state", "null-name"],
)
def test_database_constraints_reject_invalid_rows(engine: Engine, values: str) -> None:
    """Guards that the migrated schema itself refuses bad rows, even bypassing the API."""
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text(f"INSERT INTO users (name, age, birth_state) VALUES {values}"))  # noqa: S608


def test_database_refuses_client_chosen_ids(engine: Engine) -> None:
    """Guards that IDs are GENERATED ALWAYS: even direct SQL cannot pick one."""
    with pytest.raises(Exception, match="GENERATED ALWAYS"), engine.begin() as connection:
        connection.execute(
            text("INSERT INTO users (id, name, age, birth_state) VALUES (5, 'Avery', 30, 'AZ')")
        )


def test_failed_commit_rolls_back_and_session_stays_usable(engine: Engine) -> None:
    """Guards the service's rollback: a rejected write leaves no row and a working session."""
    # model_construct skips validation, so the database CHECK is what rejects it
    invalid = UserCreate.model_construct(name="Avery", age=500, birth_state="AZ")
    valid = UserCreate.model_validate(AVERY)

    with Session(engine, expire_on_commit=False) as session:
        with pytest.raises(IntegrityError):
            user_service.create_user(session, invalid)
        created = user_service.create_user(session, valid)

    assert [row["name"] for row in _stored_rows(engine)] == ["Avery Brooks"]
    assert created.id is not None


def test_requests_return_their_connections_to_the_pool(client: TestClient) -> None:
    """Guards the session lifecycle: no connection stays checked out after any response."""
    created = client.post("/api/users", json=AVERY).json()
    client.get(created_location(created["id"]))
    client.get("/api/users/999")
    client.post("/api/users", json={**AVERY, "age": "bad"})
    client.get("/readyz")

    assert client.app.state.engine.pool.checkedout() == 0


def test_migrations_downgrade_and_reapply_cleanly(alembic_config: Config, engine: Engine) -> None:
    """Guards that the initial migration is reversible and re-runnable."""
    command.downgrade(alembic_config, "base")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT to_regclass('users')")).scalar() is None

    command.upgrade(alembic_config, "head")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT to_regclass('users')")).scalar() == "users"
